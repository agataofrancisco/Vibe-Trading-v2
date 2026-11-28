"""Causal market-data access shared by live runtime and replay.

One rule decides which bars an agent may see: **a bar is usable only once it
has closed** (``open + duration <= as_of``). Live snapshots and the replay
driver both go through :func:`closed_bars`, so the agents see the same bars in
both modes, and a bar still forming at decision time never reaches them.

:class:`MarketDataGateway` wraps a set of frames and a :class:`Clock` and
refuses explicit requests for data after ``clock.now()``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Mapping

import pandas as pd

from backend.core.clock import Clock, to_naive_utc
from backend.core.timeframes import timeframe_delta


class FutureDataAccessError(LookupError):
    """A caller asked for market data that is not yet available at ``clock.now()``."""


def _naive_index(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    return index.tz_convert("UTC").tz_localize(None) if index.tz is not None else index


def bar_close_times(frame: pd.DataFrame, timeframe: str) -> pd.DatetimeIndex | None:
    """Naive-UTC close time of every bar, or ``None`` if it cannot be derived.

    Requires a monotonic ``DatetimeIndex`` (bar open times) and a known timeframe.
    """
    if frame is None or not isinstance(frame.index, pd.DatetimeIndex):
        return None
    delta = timeframe_delta(timeframe)
    if delta is None or not frame.index.is_monotonic_increasing:
        return None
    return _naive_index(frame.index) + delta


def closed_bars(
    frame: pd.DataFrame,
    timeframe: str,
    as_of: datetime,
    lookback: int | None = None,
    *,
    close_times: pd.DatetimeIndex | None = None,
) -> pd.DataFrame:
    """Bars whose close time is at or before ``as_of`` (optionally the last ``lookback``).

    * Frames without a ``DatetimeIndex`` are returned unchanged (no time to filter on).
    * Unknown timeframes fall back to ``open time <= as_of``, the most permissive
      safe rule available without a duration.
    * ``close_times`` may be passed precomputed (replay hot path).
    """
    if frame is None or frame.empty or not isinstance(frame.index, pd.DatetimeIndex):
        return frame
    decision = pd.Timestamp(to_naive_utc(as_of))
    closes = close_times if close_times is not None else bar_close_times(frame, timeframe)
    if closes is None:
        window = frame[_naive_index(frame.index) <= decision]
    else:
        window = frame.iloc[: int(closes.searchsorted(decision, side="right"))]
    if lookback is not None and lookback >= 0:
        window = window.iloc[max(0, len(window) - lookback) :]
    return window


def forming_bar_count(frame: pd.DataFrame, timeframe: str, as_of: datetime) -> int:
    """How many trailing bars are not yet closed at ``as_of`` (0 when unknown)."""
    if frame is None or frame.empty or not isinstance(frame.index, pd.DatetimeIndex):
        return 0
    return len(frame) - len(closed_bars(frame, timeframe, as_of))


class MarketDataGateway:
    """Read-only, clock-bounded view over ``symbol -> timeframe -> frame``."""

    def __init__(self, clock: Clock, frames: Mapping[str, Mapping[str, pd.DataFrame]]) -> None:
        self.clock = clock
        self._frames = {
            str(sym).upper(): {str(tf).upper(): df for tf, df in tf_map.items() if df is not None}
            for sym, tf_map in frames.items()
        }
        self._close_cache: dict[tuple[str, str], pd.DatetimeIndex | None] = {}

    def timeframes(self, symbol: str) -> tuple[str, ...]:
        return tuple(self._frames.get(str(symbol).upper(), {}))

    def _frame(self, symbol: str, timeframe: str) -> tuple[str, str, pd.DataFrame | None]:
        sym, tf = str(symbol).upper(), str(timeframe).upper()
        return sym, tf, self._frames.get(sym, {}).get(tf)

    def _closes(self, sym: str, tf: str, frame: pd.DataFrame) -> pd.DatetimeIndex | None:
        key = (sym, tf)
        if key not in self._close_cache:
            self._close_cache[key] = bar_close_times(frame, tf)
        return self._close_cache[key]

    def window(self, symbol: str, timeframe: str, lookback: int | None = None) -> pd.DataFrame | None:
        """Closed bars available at ``clock.now()``; ``None`` if the frame is unknown."""
        sym, tf, frame = self._frame(symbol, timeframe)
        if frame is None:
            return None
        return closed_bars(frame, tf, self.clock.now(), lookback, close_times=self._closes(sym, tf, frame))

    def bars_between(self, symbol: str, timeframe: str, start: datetime, end: datetime) -> pd.DataFrame | None:
        """Bars that closed in ``[start, end]``. ``end`` after ``clock.now()`` is refused."""
        now = self.clock.now()
        end_naive = to_naive_utc(end)
        if end_naive > now:
            raise FutureDataAccessError(
                f"{symbol}:{timeframe} requested until {end_naive.isoformat()}, "
                f"but only data up to {now.isoformat()} is available"
            )
        sym, tf, frame = self._frame(symbol, timeframe)
        if frame is None:
            return None
        window = closed_bars(frame, tf, end_naive, close_times=self._closes(sym, tf, frame))
        if not isinstance(window.index, pd.DatetimeIndex):
            return window
        return window[_naive_index(window.index) >= pd.Timestamp(to_naive_utc(start))]
