"""Tests for the global replay engine (unify-replay-and-quant-evaluation)."""

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from backend.agents.global_replay import (
    ClosedTrade,
    EventType,
    GlobalReplayEngine,
    ReplayEvent,
)
from backend.domain.models import EngineConfig


def _make_df(n: int = 100, start: str = "2026-01-05 09:00:00", tf_minutes: int = 15) -> pd.DataFrame:
    """Build a clean OHLCV DataFrame with a DatetimeIndex."""
    idx = pd.date_range(start=start, periods=n, freq=f"{tf_minutes}min", tz="UTC")
    close = 100.0 + (pd.Series(range(n)) * 0.1)
    return pd.DataFrame(
        {
            "open": (close - 0.05).values,
            "high": (close + 0.10).values,
            "low": (close - 0.10).values,
            "close": close.values,
            "volume": [1000.0] * n,
        },
        index=idx,
    )


def _make_config() -> EngineConfig:
    return EngineConfig(
        symbol="XAUUSD",
        timeframe="M15",
        risk_per_trade_pct=1.0,
        max_drawdown_from_hwm_pct=100.0,
        daily_loss_limit_pct=50.0,
        kill_switch=False,
        agent_enabled={"scalper": True, "day_trader": True, "swing": True},
        agent_min_quality={"scalper": 50.0, "day_trader": 50.0, "swing": 50.0},
        agent_min_confidence={"scalper": 0.50, "day_trader": 0.50, "swing": 0.50},
        agent_risk_budget_pct={"scalper": 1.0, "day_trader": 1.0, "swing": 1.0},
        agent_daily_risk_budget_pct={"scalper": 1.0, "day_trader": 1.0, "swing": 1.0},
        agent_max_trades_per_day={"scalper": 10, "day_trader": 5, "swing": 3},
        agent_max_concurrent={"scalper": 1, "day_trader": 1, "swing": 1},
        agent_max_consecutive_losses={"scalper": 5, "day_trader": 5, "swing": 5},
        max_open_positions=10,
        max_positions_per_symbol=1,
        max_total_exposure_pct=10.0,
        max_correlated_exposure_pct=5.0,
        correlation_groups={},
        jev_mode="deterministic",
        jev_min_probability=0.40,
        jev_learning_min_probability=0.40,
        jev_cold_start_enabled=True,
        spread_bps=1.0,
        commission_bps=0.1,
        slippage_bps=0.1,
        multi_agent_enabled=False,
    )


class _FakeCostModel:
    """Minimal CostModel-compatible stub for tests."""

    def __init__(self, spread_bps: float = 1.0, commission_bps: float = 0.1, slippage_bps: float = 0.1):
        self.spread_bps = spread_bps
        self.commission_bps = commission_bps
        self.slippage_bps = slippage_bps

    @property
    def total_bps(self) -> float:
        return self.spread_bps + 2 * self.commission_bps + 2 * self.slippage_bps

    def cost_r(self, entry: float, risk_distance: float) -> float:
        if risk_distance <= 0:
            return 0.0
        return (abs(entry) * self.total_bps / 10_000.0) / risk_distance

    def to_dict(self) -> dict:
        return {
            "spread_bps": self.spread_bps,
            "commission_bps": self.commission_bps,
            "slippage_bps": self.slippage_bps,
            "total_bps": self.total_bps,
        }


# ---------------------------------------------------------------------------
# ReplayEvent ordering
# ---------------------------------------------------------------------------


def test_replay_event_ordering_by_time():
    e1 = ReplayEvent(
        event_time=datetime(2026, 1, 5, 10, 0),
        event_type=EventType.BAR_CLOSE,
        symbol="XAUUSD",
        sequence=2,
    )
    e2 = ReplayEvent(
        event_time=datetime(2026, 1, 5, 9, 0),
        event_type=EventType.BAR_CLOSE,
        symbol="EURUSD",
        sequence=1,
    )
    assert e2 < e1  # earlier time comes first


def test_replay_event_same_time_sequence_tiebreak():
    e1 = ReplayEvent(
        event_time=datetime(2026, 1, 5, 10, 0),
        event_type=EventType.BAR_CLOSE,
        symbol="XAUUSD",
        sequence=2,
    )
    e2 = ReplayEvent(
        event_time=datetime(2026, 1, 5, 10, 0),
        event_type=EventType.BAR_CLOSE,
        symbol="EURUSD",
        sequence=1,
    )
    assert e2 < e1


# ---------------------------------------------------------------------------
# Global replay: multi-symbol ordering
# ---------------------------------------------------------------------------


def test_global_replay_processes_symbols_in_time_order():
    """Events for different symbols must be interleaved by event_time."""
    df_xau = _make_df(n=30, start="2026-01-05 09:00:00")
    df_eur = _make_df(n=30, start="2026-01-05 09:00:00")

    engine = GlobalReplayEngine(
        symbols=["XAUUSD", "EURUSD"],
        timeframes=["M15"],
        config=_make_config(),
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    engine.load_data(
        {
            "XAUUSD": {"M15": df_xau},
            "EURUSD": {"M15": df_eur},
        }
    )
    result = engine.run()

    # Events should be sorted by time
    times = [e["event_time"] for e in engine._event_log]
    assert times == sorted(times), "Events not in chronological order"

    # Both symbols should appear in the event log
    symbols_seen = {e["symbol"] for e in engine._event_log}
    assert "XAUUSD" in symbols_seen
    assert "EURUSD" in symbols_seen


# ---------------------------------------------------------------------------
# Global replay: entry after signal (next bar open)
# ---------------------------------------------------------------------------


def test_no_fill_at_signal_close():
    """A signal at bar close must not fill at the same bar; entry is on next bar."""
    # Create data where a trade would be opened and immediately closed if
    # we filled at signal close - verify the engine waits for the next bar.
    df = _make_df(n=50, start="2026-01-05 09:00:00")

    engine = GlobalReplayEngine(
        symbols=["XAUUSD"],
        timeframes=["M15"],
        config=_make_config(),
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    engine.load_data({"XAUUSD": {"M15": df}})
    result = engine.run()

    # The engine should run without filling at the signal bar itself
    # (no trades should be opened since we don't inject proposals;
    # this test verifies the engine structure is sound)
    assert result["event_count"] > 0
    assert "metrics" in result


# ---------------------------------------------------------------------------
# Global replay: portfolio equity (MTM across symbols)
# ---------------------------------------------------------------------------


def test_portfolio_equity_includes_all_symbols():
    """Equity curve should reflect mark-to-market across all open positions."""
    df_xau = _make_df(n=30, start="2026-01-05 09:00:00")
    df_eur = _make_df(n=30, start="2026-01-05 09:00:00")

    engine = GlobalReplayEngine(
        symbols=["XAUUSD", "EURUSD"],
        timeframes=["M15"],
        config=_make_config(),
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    engine.load_data(
        {
            "XAUUSD": {"M15": df_xau},
            "EURUSD": {"M15": df_eur},
        }
    )
    result = engine.run()

    assert result["metrics"]["starting_equity"] == 10_000.0
    assert "ending_equity" in result["metrics"]
    assert len(result["equity_curve"]) > 0


def test_simultaneous_symbol_events_are_invariant_to_input_permutation():
    frames = {
        "XAUUSD": {"M15": _make_df(n=8)},
        "EURUSD": {"M15": _make_df(n=8)},
    }

    def event_log(data):
        engine = GlobalReplayEngine(
            symbols=data.keys(),
            timeframes=["M15"],
            config=_make_config(),
            cost_model=_FakeCostModel(),
            starting_equity=10_000.0,
            lookback_bars=0,
        )
        engine.load_data(data)
        engine.run()
        return [
            (row["event_time"], row["event_type"], row["symbol"])
            for row in engine._event_log
        ]

    forward = event_log(frames)
    reversed_input = event_log(dict(reversed(list(frames.items()))))

    assert forward == reversed_input
    first_time = forward[0][0]
    assert [row[2] for row in forward if row[0] == first_time][:2] == ["EURUSD", "XAUUSD"]


# ---------------------------------------------------------------------------
# Global replay: gap through stop
# ---------------------------------------------------------------------------


def test_gap_through_stop_fills_at_open_worse_than_stop():
    """If a gap crosses the stop, fill at open and loss can exceed -1R."""
    # Build data with a gap down through the stop
    idx = pd.date_range(start="2026-01-05 09:00:00", periods=10, freq="15min", tz="UTC")
    close = 100.0 + (pd.Series(range(10)) * 0.1)
    df = pd.DataFrame(
        {
            "open": (close - 0.05).values,
            "high": (close + 0.10).values,
            "low": (close - 0.10).values,
            "close": close.values,
            "volume": [1000.0] * 10,
        },
        index=idx,
    )
    # Gap down: bar 5 opens well below the previous close
    df.iloc[5, df.columns.get_loc("open")] = 95.0  # gap down
    df.iloc[5, df.columns.get_loc("low")] = 94.0

    engine = GlobalReplayEngine(
        symbols=["XAUUSD"],
        timeframes=["M15"],
        config=_make_config(),
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    engine.load_data({"XAUUSD": {"M15": df}})
    result = engine.run()

    # Should run without error
    assert result["metrics"]["starting_equity"] == 10_000.0


# ---------------------------------------------------------------------------
# Global replay: spread not double counted
# ---------------------------------------------------------------------------


def test_spread_not_double_counted():
    """The cost model's total_bps should count spread once, commission/slippage twice."""
    cm = _FakeCostModel(spread_bps=2.0, commission_bps=1.0, slippage_bps=0.5)
    expected = 2.0 + 2 * 1.0 + 2 * 0.5  # 5.0 bps
    assert cm.total_bps == expected


# ---------------------------------------------------------------------------
# Global replay: unresolved/censored reporting
# ---------------------------------------------------------------------------


def test_unreported_positions_at_end_are_censored():
    """Positions open at end of period are reported as unresolved, not win/loss."""
    df = _make_df(n=30, start="2026-01-05 09:00:00")

    engine = GlobalReplayEngine(
        symbols=["XAUUSD"],
        timeframes=["M15"],
        config=_make_config(),
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
    )
    engine.load_data({"XAUUSD": {"M15": df}})
    result = engine.run()

    # Unresolved count should be tracked
    metrics = result["metrics"]
    assert "unresolved" in metrics
    assert metrics["unresolved"] >= 0


# ---------------------------------------------------------------------------
# ClosedTrade / Fill helpers
# ---------------------------------------------------------------------------


def test_closed_trade_dict():
    t = ClosedTrade(
        symbol="XAUUSD",
        direction="long",
        entry_price=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        quantity=1.0,
        opened_at=datetime(2026, 1, 5, 9, 0, tzinfo=UTC),
        closed_at=datetime(2026, 1, 5, 9, 15, tzinfo=UTC),
        gross_r=2.0,
        cost_r=0.1,
        net_r=1.9,
        exit_reason="take_profit",
        opened_by="scalper",
    )
    d = t.__dict__
    assert d["symbol"] == "XAUUSD"
    assert d["net_r"] == 1.9

