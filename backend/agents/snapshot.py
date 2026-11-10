from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from threading import Lock
from typing import Callable, Iterable, Mapping

import pandas as pd

from backend.domain.models import utcnow_naive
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

BarsFetcher = Callable[..., pd.DataFrame]


@dataclass
class MarketSnapshot:
    """A multi-timeframe bundle that degrades one timeframe at a time."""

    symbol: str
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    built_at: datetime = field(default_factory=utcnow_naive)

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
) -> MarketSnapshot:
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
        snapshot.frames[timeframe] = frame
        snapshot.sources[timeframe] = str(frame.attrs.get("bar_source", "broker"))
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
) -> MarketSnapshot:
    """Fetch several timeframes synchronously, degrading missing ones.

    ``get_bars`` already provides a short-lived bar cache and persisted cache.
    This helper adds a bundle cache so one agent cycle does not rebuild the same
    multi-timeframe view repeatedly.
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

    snapshot = _build_snapshot_from_results(symbol, normalized, results)
    _store_snapshot(key, snapshot)
    return snapshot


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

    snapshot = _build_snapshot_from_results(symbol, normalized, results)
    _store_snapshot(key, snapshot)
    return snapshot
