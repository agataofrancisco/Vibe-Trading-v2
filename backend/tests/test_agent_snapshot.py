from __future__ import annotations

import asyncio
import time

import pandas as pd
import pytest

from backend.agents.snapshot import (
    AGENT_TIMEFRAMES,
    DEFAULT_TIMEFRAMES,
    build_market_snapshot,
    build_market_snapshot_async,
    clear_snapshot_cache,
    timeframes_for_agent,
)


def _frame(value: float = 1.0) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "open": [value],
            "high": [value + 1.0],
            "low": [value - 1.0],
            "close": [value + 0.5],
            "volume": [100.0],
        }
    )
    frame.attrs["bar_source"] = "broker"
    return frame


def _fake_fetcher(calls: list[str] | None = None, fail: set[str] | None = None):
    fail = fail or set()

    def fetch(
        symbol: str,
        timeframe: str,
        num_bars: int,
        *,
        prefer_live: bool = False,
        venue: str = "ctrader",
        alpaca_asset_class: str | None = None,
    ) -> pd.DataFrame:
        if calls is not None:
            calls.append(timeframe)
        if timeframe in fail:
            raise RuntimeError(f"missing {timeframe}")
        frame = _frame(float(len(timeframe)))
        if timeframe == "W1":
            frame.attrs["bar_source"] = "aggregated_d1"
        return frame

    return fetch


@pytest.fixture(autouse=True)
def _clean_cache():
    clear_snapshot_cache()
    yield
    clear_snapshot_cache()


def test_snapshot_collects_all_timeframes() -> None:
    snapshot = build_market_snapshot(
        "XAUUSD",
        DEFAULT_TIMEFRAMES,
        fetcher=_fake_fetcher(),
        cache_ttl_sec=0,
    )

    assert snapshot.symbol == "XAUUSD"
    assert snapshot.available_timeframes == DEFAULT_TIMEFRAMES
    assert snapshot.missing_timeframes == ()
    assert snapshot.sources["W1"] == "aggregated_d1"
    assert snapshot.sources["M5"] == "broker"
    assert snapshot.is_usable(("M5", "H1"))


def test_snapshot_degrades_only_the_missing_timeframe() -> None:
    snapshot = build_market_snapshot(
        "EURUSD",
        ("M5", "H1", "D1"),
        fetcher=_fake_fetcher(fail={"H1"}),
        cache_ttl_sec=0,
    )

    assert snapshot.available_timeframes == ("M5", "D1")
    assert snapshot.missing_timeframes == ("H1",)
    assert "missing H1" in snapshot.errors["H1"]
    assert snapshot.is_usable(("M5",))
    assert not snapshot.is_usable(("M5", "H1"))


def test_snapshot_cache_reuses_the_bundle() -> None:
    calls: list[str] = []
    fetcher = _fake_fetcher(calls=calls)

    first = build_market_snapshot(
        "GBPUSD",
        ("M5", "M15"),
        fetcher=fetcher,
        cache_ttl_sec=60,
    )
    second = build_market_snapshot(
        "GBPUSD",
        ("M5", "M15"),
        fetcher=fetcher,
        cache_ttl_sec=60,
    )

    assert first is second
    assert calls == ["M5", "M15"]


def test_snapshot_rejects_unknown_timeframes() -> None:
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        build_market_snapshot("XAUUSD", ("M5", "M2"), fetcher=_fake_fetcher())


def test_agent_timeframes_are_contiguous() -> None:
    assert timeframes_for_agent("scalper") == ("M1", "M5", "M15")
    assert timeframes_for_agent("day_trader") == ("M15", "H1", "H4")
    assert timeframes_for_agent("swing") == ("H4", "D1", "W1")
    assert timeframes_for_agent("unknown") == DEFAULT_TIMEFRAMES
    assert AGENT_TIMEFRAMES["swing"][-1] == "W1"


def test_async_snapshot_times_out_one_timeframe_without_losing_others() -> None:
    def slow_fetcher(
        symbol: str,
        timeframe: str,
        num_bars: int,
        *,
        prefer_live: bool = False,
        venue: str = "ctrader",
        alpaca_asset_class: str | None = None,
    ) -> pd.DataFrame:
        if timeframe == "H1":
            time.sleep(0.25)
        return _frame()

    snapshot = asyncio.run(
        build_market_snapshot_async(
            "US30",
            ("M15", "H1"),
            fetcher=slow_fetcher,
            cache_ttl_sec=0,
            timeframe_timeout_sec=0.05,
            symbol_timeout_sec=0.5,
        )
    )

    assert snapshot.available_timeframes == ("M15",)
    assert snapshot.missing_timeframes == ("H1",)
    assert "TimeoutError" in snapshot.errors["H1"]


def test_async_snapshot_returns_partial_results_on_symbol_timeout() -> None:
    def slow_fetcher(
        symbol: str,
        timeframe: str,
        num_bars: int,
        *,
        prefer_live: bool = False,
        venue: str = "ctrader",
        alpaca_asset_class: str | None = None,
    ) -> pd.DataFrame:
        if timeframe == "D1":
            time.sleep(0.25)
        return _frame()

    snapshot = asyncio.run(
        build_market_snapshot_async(
            "NAS100",
            ("H4", "D1"),
            fetcher=slow_fetcher,
            cache_ttl_sec=0,
            timeframe_timeout_sec=5.0,
            symbol_timeout_sec=0.05,
        )
    )

    assert "H4" in snapshot.frames
    assert "D1" in snapshot.errors
