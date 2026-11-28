"""Injected clock and causal market-data access (injected-clock-causal-access).

Covers: clock semantics, the single "closed bar" rule, the gateway refusing the
future, prefix invariance of agent features, live snapshot dropping the bar that
is still forming, and live/replay parity of what the agents see.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from backend.agents import features
from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.replay_pipeline import ReplayPipelineDriver
from backend.agents.snapshot import build_market_snapshot, clear_snapshot_cache
from backend.core.clock import (
    ClockWentBackwardsError,
    FrozenClock,
    ReplayClock,
    SystemClock,
)
from backend.core.market_data_gateway import (
    FutureDataAccessError,
    MarketDataGateway,
    closed_bars,
    forming_bar_count,
)
from backend.domain.models import EngineConfig

T0 = datetime(2026, 10, 28, 13, 0)


def _frame(start: datetime, periods: int, minutes: int, *, seed: int = 7, tz: str | None = None) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 2400 + np.cumsum(rng.normal(0, 1.0, periods))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + rng.uniform(0.1, 1.0, periods)
    low = np.minimum(open_, close) - rng.uniform(0.1, 1.0, periods)
    index = pd.date_range(start, periods=periods, freq=f"{minutes}min", tz=tz)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": 100.0}, index=index
    )


@pytest.fixture(autouse=True)
def _clean_cache():
    clear_snapshot_cache()
    yield
    clear_snapshot_cache()


# --------------------------------------------------------------------------- clock


def test_system_clock_is_naive_utc():
    now = SystemClock().now()
    assert now.tzinfo is None
    assert abs((datetime.now(UTC).replace(tzinfo=None) - now).total_seconds()) < 5


def test_replay_clock_is_monotonic():
    clock = ReplayClock()
    with pytest.raises(RuntimeError):
        clock.now()
    clock.advance_to(T0)
    clock.advance_to(T0)  # same instant is allowed (several symbols per bar)
    clock.advance_to(T0 + timedelta(minutes=15))
    with pytest.raises(ClockWentBackwardsError):
        clock.advance_to(T0)
    assert clock.now() == T0 + timedelta(minutes=15)


def test_clocks_normalize_aware_input_to_naive_utc():
    aware = datetime(2026, 10, 28, 14, 0, tzinfo=UTC)
    assert FrozenClock(aware).now() == datetime(2026, 10, 28, 14, 0)
    clock = ReplayClock(aware)
    assert clock.now().tzinfo is None


def test_frozen_clock_set_and_tick():
    clock = FrozenClock(T0)
    clock.tick(timedelta(minutes=5))
    assert clock.now() == T0 + timedelta(minutes=5)
    clock.set(T0)
    assert clock.now() == T0


# --------------------------------------------------------------------------- closed-bar rule


def test_forming_bar_is_excluded():
    frame = _frame(T0, 3, 15)  # opens 13:00, 13:15, 13:30
    window = closed_bars(frame, "M15", T0 + timedelta(minutes=40))
    assert list(window.index) == list(frame.index[:2])  # 13:30 bar closes at 13:45
    assert forming_bar_count(frame, "M15", T0 + timedelta(minutes=40)) == 1


def test_bar_is_usable_exactly_at_its_close():
    frame = _frame(T0, 3, 15)
    assert len(closed_bars(frame, "M15", T0 + timedelta(minutes=45))) == 3


def test_timezone_aware_index_uses_utc():
    frame = _frame(T0, 3, 15, tz="UTC")
    assert len(closed_bars(frame, "M15", T0 + timedelta(minutes=40))) == 2


def test_lookback_and_unknown_timeframe_and_rangeindex():
    frame = _frame(T0, 10, 15)
    assert len(closed_bars(frame, "M15", T0 + timedelta(hours=10), lookback=3)) == 3
    # unknown duration: fall back to open time <= as_of
    assert len(closed_bars(frame, "X7", T0 + timedelta(minutes=40))) == 3
    plain = frame.reset_index(drop=True)
    assert closed_bars(plain, "M15", T0) is plain


# --------------------------------------------------------------------------- gateway


def test_gateway_refuses_future_range_and_reveals_bars_as_time_passes():
    frame = _frame(T0, 8, 15)
    clock = FrozenClock(T0 + timedelta(minutes=30))
    gateway = MarketDataGateway(clock, {"xauusd": {"m15": frame}})

    assert len(gateway.window("XAUUSD", "M15")) == 2
    with pytest.raises(FutureDataAccessError):
        gateway.bars_between("XAUUSD", "M15", T0, T0 + timedelta(hours=1))

    clock.tick(timedelta(minutes=15))
    assert len(gateway.window("XAUUSD", "M15")) == 3
    between = gateway.bars_between("XAUUSD", "M15", T0 + timedelta(minutes=15), clock.now())
    assert list(between.index) == list(frame.index[1:3])
    assert gateway.window("XAUUSD", "H4") is None


def test_agent_features_are_prefix_invariant():
    """Features computed at t only depend on data available at t."""
    full = _frame(T0, 400, 15, seed=11)
    as_of = T0 + timedelta(minutes=15 * 250 + 7)
    truncated = full.iloc[:251]  # includes the bar forming at as_of
    from_full = closed_bars(full, "M15", as_of, lookback=200)
    from_prefix = closed_bars(truncated, "M15", as_of, lookback=200)
    pd.testing.assert_frame_equal(from_full, from_prefix)
    for fn in (features.atr, features.relative_volume, features.trend_strength, features.market_structure):
        assert fn(from_full) == fn(from_prefix)


# --------------------------------------------------------------------------- live snapshot


def _fetcher(frames: dict[str, pd.DataFrame]):
    def fetch(symbol, timeframe, num_bars, *, prefer_live=False, venue="ctrader", alpaca_asset_class=None):
        return frames[timeframe].copy()

    return fetch


def test_live_snapshot_drops_forming_bar_but_keeps_its_price_for_marking():
    frame = _frame(T0, 4, 15)  # last bar opens 13:45, still forming at 13:52
    clock = FrozenClock(T0 + timedelta(minutes=52))
    snapshot = build_market_snapshot(
        "XAUUSD", ("M15",), fetcher=_fetcher({"M15": frame}), cache_ttl_sec=0, clock=clock
    )
    seen = snapshot.frame("M15")
    assert list(seen.index) == list(frame.index[:3])
    assert seen.attrs["forming_bars_dropped"] == 1
    assert seen.attrs["forming_close"] == pytest.approx(float(frame["close"].iloc[-1]))
    assert snapshot.as_of == frame.index[2].to_pydatetime()


def test_live_snapshot_with_only_a_forming_bar_degrades_that_timeframe():
    clock = FrozenClock(T0 + timedelta(minutes=5))
    snapshot = build_market_snapshot(
        "XAUUSD",
        ("M15", "M1"),
        fetcher=_fetcher({"M15": _frame(T0, 1, 15), "M1": _frame(T0, 5, 1)}),
        cache_ttl_sec=0,
        clock=clock,
    )
    assert "M15" in snapshot.errors and "forming" in snapshot.errors["M15"]
    assert len(snapshot.frame("M1")) == 5


def test_live_and_replay_show_agents_the_same_bars():
    data = {"M15": _frame(T0, 120, 15, seed=3), "H1": _frame(T0, 30, 60, seed=4)}
    engine = GlobalReplayEngine(
        symbols=("XAUUSD",), timeframes=tuple(data), config=EngineConfig(), cost_model=None
    )
    engine.load_data({"XAUUSD": data})
    driver = ReplayPipelineDriver(
        engine=engine, agents=[], config=EngineConfig(), cost_model=None, primary_timeframe="M15", lookback=600
    )
    for minutes in (15 * 40, 15 * 40 + 9, 15 * 97 + 14):
        decision_time = T0 + timedelta(minutes=minutes)
        replay_view = driver._build_snapshot("XAUUSD", decision_time)
        clear_snapshot_cache()
        live_view = build_market_snapshot(
            "XAUUSD", ("M15", "H1"), fetcher=_fetcher(data), cache_ttl_sec=0, clock=FrozenClock(decision_time)
        )
        for tf in data:
            assert list(live_view.frame(tf).index) == list(replay_view.frames[tf].index), (tf, decision_time)


def test_replay_driver_advances_a_monotonic_clock():
    frame = _frame(T0, 40, 15)
    engine = GlobalReplayEngine(symbols=("XAUUSD",), timeframes=("M15",), config=EngineConfig(), cost_model=None)
    engine.load_data({"XAUUSD": {"M15": frame}})
    clock = ReplayClock()
    driver = ReplayPipelineDriver(
        engine=engine, agents=[], config=EngineConfig(), cost_model=None, primary_timeframe="M15", clock=clock
    )
    driver.run()
    assert clock.now() == (frame.index[-1] + timedelta(minutes=15)).to_pydatetime()
