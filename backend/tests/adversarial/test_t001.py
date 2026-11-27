"""T001: Future bar mutation — causality.

Replay deterministically with decisions recorded up to bar i. Then mutate a
later bar arbitrarily and re-run. All decisions up to bar i must be identical
byte for byte.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.replay_pipeline import ReplayPipelineDriver
from backend.agents.scalper import ScalperAgent
from backend.domain.models import EngineConfig


def _config() -> EngineConfig:
    return EngineConfig(
        default_symbol="XAUUSD",
        default_timeframe="M15",
        risk_per_trade_pct=1.0,
        max_open_positions=1,
        max_positions_per_symbol=1,
        multi_agent_enabled=True,
        agent_enabled={"scalper": True, "day_trader": False, "swing": False},
        agent_min_quality={"scalper": 50.0},
        agent_min_confidence={"scalper": 0.5},
        agent_risk_budget_pct={"scalper": 1.0},
        agent_daily_risk_budget_pct={"scalper": 10.0},
        agent_max_trades_per_day={"scalper": 10},
        agent_max_concurrent={"scalper": 1},
        agent_max_consecutive_losses={"scalper": 5},
        jev_mode="deterministic",
        jev_min_probability=0.40,
        jev_learning_min_probability=0.40,
        jev_cold_start_enabled=True,
        max_spread_bps=8.0,
        max_drawdown_from_hwm_pct=15.0,
        daily_loss_limit_pct=5.0,
        kill_switch=False,
    )


def _build_frame(start: datetime, n: int, base: float = 2000.0) -> list[dict]:
    import pandas as pd

    rows = []
    t = start
    price = base
    for i in range(n):
        rows.append(
            {
                "timestamp": t,
                "open": price,
                "high": price + 0.5,
                "low": price - 0.5,
                "close": price + (0.1 if i % 2 == 0 else -0.1),
                "volume": 100.0,
            }
        )
        t = t + timedelta(minutes=15)
        price = rows[-1]["close"]
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.set_index("timestamp")
    df.index = df.index.tz_convert("UTC").tz_localize(None)
    return df


def _run_engine(frame, cut_idx: int):
    config = _config()
    engine = GlobalReplayEngine(
        symbols=("XAUUSD",),
        timeframes=("M15",),
        config=config,
        cost_model=None,
        starting_equity=10.0,
        lookback_bars=10,
        max_concurrent_positions=1,
    )
    engine.load_data({"XAUUSD": {"M15": frame}})
    driver = ReplayPipelineDriver(
        engine=engine,
        agents=[ScalperAgent()],
        config=config,
        cost_model=None,
        jev_mode="deterministic",
        starting_equity=10.0,
    )
    return driver.run()


def test_t001_future_bar_mutation_does_not_change_earlier_decisions():
    start = datetime(2026, 10, 28, 13, 0, tzinfo=UTC)
    frame = _build_frame(start, n=60)
    cut_idx = 30  # decisions up to bar 30

    result_a = _run_engine(frame, cut_idx)

    # Mutate a bar AFTER cut_idx arbitrarily.
    import pandas as pd

    frame_b = frame.copy()
    frame_b.iloc[cut_idx + 10, frame_b.columns.get_loc("close")] = 999999.0
    frame_b.iloc[cut_idx + 10, frame_b.columns.get_loc("high")] = 1000000.0

    result_b = _run_engine(frame_b, cut_idx)

    # Decisions/trades up to the cut bar must be identical.
    trades_a = [t for t in result_a.trades if t.opened_at is not None]
    trades_b = [t for t in result_b.trades if t.opened_at is not None]

    early_a = [
        (t.proposal_id, t.entry, t.stop_loss, t.take_profit, t.net_r)
        for t in trades_a
        if t.opened_at <= frame.index[cut_idx]
    ]
    early_b = [
        (t.proposal_id, t.entry, t.stop_loss, t.take_profit, t.net_r)
        for t in trades_b
        if t.opened_at <= frame.index[cut_idx]
    ]
    assert early_a == early_b, "Decisions before the mutated bar changed — future leakage"
