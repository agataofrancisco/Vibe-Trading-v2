from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock
from typing import Callable, Iterable, Mapping

import pandas as pd

from backend.core.clock import Clock, resolve_clock
from backend.core.market_data_gateway import closed_bars
from backend.domain.models import utcnow_naive
from backend.services.causal_snapshot import (
    CausalSnapshot,
    DataQuality,
    FeatureRef,
    FrameRef,
    QuoteRef,
    SessionRef,
    compute_session,
    validate_frame_quality,
    _utc_naive,
)
from backend.services.market_data import get_bars

DEFAULT_TIMEFRAMES: tuple[str, ...] = (
    "M1",
    "M5",
    "M15",
    "M30",
    "H1",
    "H4",
    "D1",
    "W1",
)

AGENT_TIMEFRAMES: dict[str, tuple[str, ...]] = {
    "scalper": ("M1", "M5", "M15"),
    "day_trader": ("M15", "H1", "H4"),
    "swing": ("H4", "D1", "W1"),
}

SCHEMA_VERSION = "1.0.0"

BarsFetcher = Callable[..., pd.DataFrame]


@dataclass
class MarketSnapshot:
    """A multi-timeframe bundle that degrades one timeframe at a time.

    Causal fields (``snapshot_id``, ``as_of``, ``feature_refs``,
    ``data_quality``, ``session``) make the snapshot point-in-time and
    referenceable by proposals. A snapshot is immutable once published.
    """

    symbol: str
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    built_at: datetime = field(default_factory=utcnow_naive)
    snapshot_id: str = field(default_factory=lambda: uuid.uuid4().hex[:24])
    schema_version: str = SCHEMA_VERSION
    mode: str = "backtest"
    as_of: datetime | None = None
    feature_refs: dict[str, FeatureRef] = field(default_factory=dict)
    data_quality: DataQuality | None = None
    session: SessionRef | None = None

    @property
    def available_timeframes(self) -> tuple[str, ...]:
        return tuple(self.frames)

    @property
    def missing_timeframes(self) -> tuple[str, ...]:
        return tuple(self.errors)

    def frame(self, timeframe: str) -> pd.DataFrame | None:
        return self.frames.get(str(timeframe).upper())

    def is_usable(self, required: Iterable[str] = ("M5",)) -> bool:
        return all(str(tf).upper() in self.frames for tf in required)

    def to_causal_snapshot(
        self,
        *,
        trigger_timeframe: str,
        quote: QuoteRef | None = None,
        mode: str = "backtest",
    ) -> CausalSnapshot:
        """Convert this bundle into an immutable ``CausalSnapshot``.

        Each frame is wrapped in a ``FrameRef`` with its last closed bar time
        and status. Data quality is (re)validated against the evaluation time.
        """
        evaluated_now = self.as_of or self.built_at or utcnow_naive()
        frames: dict[str, FrameRef] = {}
        for tf, df in self.frames.items():
            last_closed = None
            if isinstance(df.index, pd.DatetimeIndex) and len(df) > 0:
                last_closed = df.index[-1].to_pydatetime()
            frames[tf.upper()] = FrameRef(
                timeframe=tf.upper(),
                bars=df,
                last_closed_at=last_closed,
                status="closed",
                available_at=last_closed,
            )

        quality = self.data_quality
        if quality is None:
            primary_tf = trigger_timeframe.upper()
            primary_df = self.frames.get(primary_tf)
            quality = validate_frame_quality(primary_tf, primary_df, now=evaluated_now)

        return CausalSnapshot(
            schema_version=self.schema_version,
            snapshot_id=self.snapshot_id,
            mode=mode,
            symbol=self.symbol.upper(),
            as_of=self.as_of if self.as_of is not None else evaluated_now,
            trigger_timeframe=trigger_timeframe.upper(),
            quote=quote or QuoteRef(),
            frames=frames,
            feature_refs=tuple(self.feature_refs.values()),
            data_quality=quality or DataQuality(),
            session=self.session,
        )


_SNAPSHOT_CACHE: dict[tuple, tuple[datetime, MarketSnapshot]] = {}
_CACHE_LOCK = Lock()


def clear_snapshot_cache() -> None:
    with _CACHE_LOCK:
        _SNAPSHOT_CACHE.clear()


def timeframes_for_agent(agent: str) -> tuple[str, ...]:
    return AGENT_TIMEFRAMES.get(str(agent).strip().lower(), DEFAULT_TIMEFRAMES)


def _normalize_timeframes(timeframes: Iterable[str] | None) -> tuple[str, ...]:
    source = timeframes or DEFAULT_TIMEFRAMES
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in source:
        timeframe = str(raw).strip().upper()
        if not timeframe or timeframe in seen:
            continue
        if timeframe not in DEFAULT_TIMEFRAMES:
            raise ValueError(f"Unsupported timeframe '{raw}'.")
        seen.add(timeframe)
        normalized.append(timeframe)
    if not normalized:
        raise ValueError("At least one timeframe is required.")
    return tuple(normalized)


def _cache_key(
    symbol: str,
    timeframes: tuple[str, ...],
    num_bars: int,
    venue: str,
    alpaca_asset_class: str | None,
    prefer_live: bool,
) -> tuple:
    return (
        symbol.upper(),
        timeframes,
        int(num_bars),
        venue,
        alpaca_asset_class,
        bool(prefer_live),
    )


def _cached_snapshot(key: tuple, ttl_sec: float) -> MarketSnapshot | None:
    if ttl_sec <= 0:
        return None
    now = utcnow_naive()
    with _CACHE_LOCK:
        cached = _SNAPSHOT_CACHE.get(key)
        if cached is None:
            return None
        stored_at, snapshot = cached
        if (now - stored_at).total_seconds() >= ttl_sec:
            _SNAPSHOT_CACHE.pop(key, None)
            return None
        return snapshot


def _store_snapshot(key: tuple, snapshot: MarketSnapshot) -> None:
    with _CACHE_LOCK:
        _SNAPSHOT_CACHE[key] = (snapshot.built_at, snapshot)


def _fetch_one(
    fetcher: BarsFetcher,
    *,
    symbol: str,
    timeframe: str,
    num_bars: int,
    venue: str,
    alpaca_asset_class: str | None,
    prefer_live: bool,
) -> pd.DataFrame:
    frame = fetcher(
        symbol=symbol,
        timeframe=timeframe,
        num_bars=num_bars,
        prefer_live=prefer_live,
        venue=venue,
        alpaca_asset_class=alpaca_asset_class,
    )
    if frame is None or frame.empty:
        raise ValueError(f"No bars returned for {symbol}:{timeframe}.")
    return frame


def _build_snapshot_from_results(
    symbol: str,
    timeframes: tuple[str, ...],
    results: Mapping[str, object],
    decision_time: datetime | None = None,
) -> MarketSnapshot:
    """Assemble frames, keeping only bars already closed at ``decision_time``.

    Brokers are queried up to "now", so the last bar returned can still be
    forming. Agents must never decide on it: replay never shows it to them, and
    live must match replay (same rule: ``backend.core.market_data_gateway.closed_bars``).
    """
    snapshot = MarketSnapshot(symbol=symbol.upper())
    for timeframe in timeframes:
        result = results.get(timeframe)
        if isinstance(result, Exception):
            snapshot.errors[timeframe] = f"{type(result).__name__}: {result}"
            continue
        if result is None:
            snapshot.errors[timeframe] = "No snapshot result."
            continue
        frame = result
        if frame is None or frame.empty:
            snapshot.errors[timeframe] = "No bars returned."
            continue
        source = str(frame.attrs.get("bar_source", "broker"))
        if decision_time is not None:
            closed = closed_bars(frame, timeframe, decision_time)
            if closed is None or closed.empty:
                snapshot.errors[timeframe] = (
                    f"No closed bars at {decision_time.isoformat()} (only a forming bar was returned)."
                )
                continue
            if len(closed) != len(frame):
                closed = closed.copy()
                closed.attrs.update(frame.attrs)
                closed.attrs["forming_bars_dropped"] = len(frame) - len(closed)
                if "close" in frame.columns:
                    # Freshest price, for marking open positions only (never a signal input).
                    closed.attrs["forming_close"] = float(frame["close"].iloc[-1])
            frame = closed
        snapshot.frames[timeframe] = frame
        snapshot.sources[timeframe] = source
    return snapshot


def _finish_snapshot(
    symbol: str,
    normalized: tuple[str, ...],
    results: Mapping[str, object],
    *,
    key: tuple,
    as_of: datetime | None,
    session_timezone: str,
    clock: Clock | None,
) -> MarketSnapshot:
    """Shared tail of the sync and async builders (one place, so they cannot drift)."""
    decision_time = resolve_clock(clock).now()
    snapshot = _build_snapshot_from_results(symbol, normalized, results, decision_time)
    trigger_df = snapshot.frames.get(normalized[0].upper())
    # The trigger timeframe may have timed out or held only a forming bar (degraded snapshot).
    trigger_ok = trigger_df is not None and isinstance(trigger_df.index, pd.DatetimeIndex) and len(trigger_df) > 0

    # Pin as_of to the latest closed bar of the trigger timeframe when not given.
    if as_of is None:
        as_of = trigger_df.index[-1].to_pydatetime() if trigger_ok else utcnow_naive()
    snapshot.as_of = _utc_naive(as_of)

    # Session from the latest closed bar of the primary timeframe.
    session_ts = trigger_df.index[-1].to_pydatetime() if trigger_ok else None
    snapshot.session = compute_session(session_ts, timezone_name=session_timezone)

    _store_snapshot(key, snapshot)
    return snapshot


def build_market_snapshot(
    symbol: str,
    timeframes: Iterable[str] | None = None,
    *,
    num_bars: int = 600,
    venue: str = "ctrader",
    alpaca_asset_class: str | None = None,
    prefer_live: bool = False,
    fetcher: BarsFetcher | None = None,
    cache_ttl_sec: float = 5.0,
    as_of: datetime | None = None,
    session_timezone: str = "Europe/London",
    clock: Clock | None = None,
) -> MarketSnapshot:
    """Fetch several timeframes synchronously, degrading missing ones.

    ``get_bars`` already provides a short-lived bar cache and persisted cache.
    This helper adds a bundle cache so one agent cycle does not rebuild the same
    multi-timeframe view repeatedly.

    ``as_of`` pins the decision time; when omitted it is derived from the
    latest closed bar of the primary timeframe. Bars still forming at
    ``clock.now()`` (default: system clock) are dropped before agents see them. ``session_timezone`` selects
    the IANA timezone used for session labels (DST is handled by zoneinfo).
    """

    normalized = _normalize_timeframes(timeframes)
    key = _cache_key(
        symbol,
        normalized,
        num_bars,
        venue,
        alpaca_asset_class,
        prefer_live,
    )
    cached = _cached_snapshot(key, cache_ttl_sec)
    if cached is not None:
        return cached

    fetch = fetcher or get_bars
    results: dict[str, object] = {}
    for timeframe in normalized:
        try:
            results[timeframe] = _fetch_one(
                fetch,
                symbol=symbol,
                timeframe=timeframe,
                num_bars=num_bars,
                venue=venue,
                alpaca_asset_class=alpaca_asset_class,
                prefer_live=prefer_live,
            )
        except Exception as exc:  # one bad timeframe must not kill the bundle
            results[timeframe] = exc

    return _finish_snapshot(
        symbol, normalized, results, key=key, as_of=as_of, session_timezone=session_timezone, clock=clock
    )


async def build_market_snapshot_async(
    symbol: str,
    timeframes: Iterable[str] | None = None,
    *,
    num_bars: int = 600,
    venue: str = "ctrader",
    alpaca_asset_class: str | None = None,
    prefer_live: bool = False,
    fetcher: BarsFetcher | None = None,
    cache_ttl_sec: float = 5.0,
    timeframe_timeout_sec: float = 15.0,
    symbol_timeout_sec: float = 30.0,
    as_of: datetime | None = None,
    session_timezone: str = "Europe/London",
    clock: Clock | None = None,
) -> MarketSnapshot:
    """Async wrapper with a per-timeframe and a per-symbol timeout."""

    normalized = _normalize_timeframes(timeframes)
    key = _cache_key(
        symbol,
        normalized,
        num_bars,
        venue,
        alpaca_asset_class,
        prefer_live,
    )
    cached = _cached_snapshot(key, cache_ttl_sec)
    if cached is not None:
        return cached

    fetch = fetcher or get_bars

    async def run_one(timeframe: str) -> object:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(
                    _fetch_one,
                    fetch,
                    symbol=symbol,
                    timeframe=timeframe,
                    num_bars=num_bars,
                    venue=venue,
                    alpaca_asset_class=alpaca_asset_class,
                    prefer_live=prefer_live,
                ),
                timeout=timeframe_timeout_sec,
            )
        except Exception as exc:
            return exc

    tasks = {
        timeframe: asyncio.create_task(run_one(timeframe))
        for timeframe in normalized
    }
    done, pending = await asyncio.wait(
        tasks.values(),
        timeout=symbol_timeout_sec,
    )
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)

    results: dict[str, object] = {}
    for timeframe, task in tasks.items():
        if task in done:
            results[timeframe] = task.result()
        else:
            results[timeframe] = TimeoutError(
                f"Snapshot timed out after {symbol_timeout_sec:.1f}s for {symbol}:{timeframe}."
            )

    return _finish_snapshot(
        symbol, normalized, results, key=key, as_of=as_of, session_timezone=session_timezone, clock=clock
    )
