"""Shared fixtures for adversarial tests.

All fixtures construct real components (agents, risk gate, GlobalReplayEngine,
causal snapshots) — no mocks of the component under test. Mocks are only used
at external boundaries (broker, AI provider, remote DB) where explicitly
allowed by the battery spec.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from backend.agents.base import AgentContext
from backend.agents.day_trader import DayTraderAgent
from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.jev import evaluate_proposal, jev_context_for_proposal
from backend.agents.orchestrator import (
    AgentUsage,
    OrchestratorContext,
    select_proposal,
)
from backend.agents.risk_gate import (
    EquitySnapshot,
    RiskGateContext,
    evaluate_global_risk,
)
from backend.agents.snapshot import MarketSnapshot
from backend.agents.scalper import ScalperAgent
from backend.agents.swing import SwingAgent
from backend.domain.agent_models import TradeProposal
from backend.domain.models import EngineConfig


def _make_ohlcv(
    start: datetime,
    n: int,
    minutes: int = 15,
    base: float = 2000.0,
    seed: int = 0,
) -> pd.DataFrame:
    """Build a deterministic OHLCV frame with no future leakage."""
    import random

    rng = random.Random(seed)
    rows = []
    t = start
    price = base
    for _ in range(n):
        change = rng.uniform(-0.5, 0.5)
        open_p = price
        high = open_p + abs(rng.uniform(0, 0.8))
        low = open_p - abs(rng.uniform(0, 0.8))
        close = open_p + change
        close = max(low, min(high, close))
        volume = rng.uniform(100, 1000)
        rows.append((t, open_p, high, low, close, volume))
        t += timedelta(minutes=minutes)
        price = close
    df = pd.DataFrame(
        rows, columns=["timestamp", "open", "high", "low", "close", "volume"]
    )
    df = df.set_index("timestamp")
    df.index = df.index.tz_localize(UTC)
    return df


@pytest.fixture
def causal_frame():
    """A small M15 frame starting at a known time."""
    start = datetime(2026, 10, 28, 13, 0, tzinfo=UTC)
    return _make_ohlcv(start, n=100, minutes=15, base=2000.0, seed=42)


@pytest.fixture
def engine_config():
    return EngineConfig(
        default_symbol="XAUUSD",
        default_timeframe="M15",
        risk_per_trade_pct=1.0,
        max_open_positions=1,
        max_positions_per_symbol=1,
        multi_agent_enabled=True,
        agent_enabled={"scalper": True, "day_trader": True, "swing": True},
        agent_min_quality={"scalper": 50.0, "day_trader": 50.0, "swing": 50.0},
        agent_min_confidence={"scalper": 0.5, "day_trader": 0.5, "swing": 0.5},
        agent_risk_budget_pct={"scalper": 1.0, "day_trader": 1.0, "swing": 1.0},
        agent_daily_risk_budget_pct={"scalper": 10.0, "day_trader": 5.0, "swing": 3.0},
        agent_max_trades_per_day={"scalper": 10, "day_trader": 5, "swing": 3},
        agent_max_concurrent={"scalper": 1, "day_trader": 1, "swing": 1},
        agent_max_consecutive_losses={"scalper": 5, "day_trader": 5, "swing": 5},
        jev_mode="deterministic",
        jev_min_probability=0.40,
        jev_learning_min_probability=0.40,
        jev_cold_start_enabled=True,
        max_spread_bps=8.0,
        max_drawdown_from_hwm_pct=15.0,
        daily_loss_limit_pct=5.0,
        kill_switch=False,
    )


@pytest.fixture
def replay_engine(causal_frame, engine_config):
    """A GlobalReplayEngine loaded with XAUUSD M15 data."""
    engine = GlobalReplayEngine(
        symbols=("XAUUSD",),
        timeframes=("M15",),
        config=engine_config,
        cost_model=None,
        starting_equity=10.0,
        lookback_bars=30,
        max_concurrent_positions=1,
    )
    engine.load_data({"XAUUSD": {"M15": causal_frame}})
    return engine


@pytest.fixture
def agents():
    return [ScalperAgent(), DayTraderAgent(), SwingAgent()]


@pytest.fixture
def snapshot_builder(causal_frame):
    """Build a causal MarketSnapshot up to a given bar index."""

    def build(idx: int):
        from backend.agents.snapshot import MarketSnapshot

        causal = causal_frame.iloc[: idx + 1]
        return MarketSnapshot(symbol="XAUUSD", frames={"M15": causal})

    return build


@pytest.fixture
def run_pipeline_cycle(engine_config, agents, snapshot_builder):
    """Run one agent-pipeline cycle at a given bar index.

    Returns (proposals, verdicts, decision, risk) using real components.
    """

    def run(idx: int, now: datetime | None = None):
        snapshot = snapshot_builder(idx)
        if now is None:
            ts = causal_frame.index[idx]
            now = ts.to_pydatetime().replace(tzinfo=None) if ts.tzinfo is not None else ts.to_pydatetime()
        context = AgentContext(
            symbol="XAUUSD",
            snapshot=snapshot,
            config=engine_config,
            spread_bps=1.0,
            now=now,
        )
        proposals = []
        verdicts = []
        for agent in agents:
            if not engine_config.agent_enabled.get(agent.key, False):
                continue
            proposal = agent.propose(context)
            if proposal is None:
                continue
            jev_context = jev_context_for_proposal(
                proposal,
                config=engine_config,
                spread_bps=1.0,
                jev_store=None,
                decision_now=now,
            )
            proposal.context["jev_context"] = dict(vars(jev_context))
            verdict = evaluate_proposal(
                proposal,
                jev_context,
                mode="deterministic",
                llm_client=None,
                analyst_client=None,
            )
            proposals.append(proposal)
            verdicts.append(verdict)
        if not proposals:
            return [], [], None, None
        decision = select_proposal(
            proposals,
            verdicts,
            OrchestratorContext(
                symbol="XAUUSD",
                config=engine_config,
                open_position=None,
                usage=AgentUsage(trades_today={}, open_positions={}),
            ),
        )
        if decision.selected is None:
            return proposals, verdicts, None, None
        selected = decision.selected
        verdict_by_id = {v.proposal_id: v for v in verdicts}
        selected_verdict = verdict_by_id[selected.proposal_id]
        risk = evaluate_global_risk(
            selected,
            selected_verdict,
            RiskGateContext(
                symbol="XAUUSD",
                config=engine_config,
                equity=10.0,
                equity_history=[],
                positions=[],
                agent_risk_used={},
                agent_daily_risk_used={},
                consecutive_losses={},
                trades_today={},
                spread_bps=1.0,
                daily_loss_pct=None,
                manual_kill_switch=False,
            ),
        )
        return proposals, verdicts, decision, risk

    return run
