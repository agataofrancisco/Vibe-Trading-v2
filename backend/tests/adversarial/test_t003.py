"""T003: Concurrent proposals — risk.

max_open_positions = 1 and two approved proposals on different symbols evaluated
concurrently: only one risk reservation is granted, the other is rejected with
MAX_OPEN_POSITIONS.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from backend.agents.risk_gate import (
    PositionRisk,
    RiskGateContext,
    evaluate_global_risk,
)
from backend.domain.agent_models import TradeProposal, JevVerdict
from backend.domain.models import EngineConfig


def _config():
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


def _proposal(symbol: str, proposal_id: str) -> TradeProposal:
    return TradeProposal(
        proposal_id=proposal_id,
        agent="scalper",
        symbol=symbol,
        timeframe="M15",
        direction="long",
        entry=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        rr=2.0,
        confidence=0.8,
        quality_score=80.0,
        bar_timestamp=datetime(2026, 10, 28, 13, 0, tzinfo=UTC),
    )


def _verdict(proposal_id: str) -> JevVerdict:
    return JevVerdict(
        proposal_id=proposal_id,
        source="deterministic",
        probability=0.8,
        confidence=0.8,
        recommendation="approve",
        size_multiplier=1.0,
    )


def _risk_ctx(config, equity: float = 10.0, positions: int = 0):
    pos_list = [
        PositionRisk(symbol="XAUUSD", direction="long", risk_amount=0.1, agent="scalper")
        for _ in range(positions)
    ]
    return RiskGateContext(
        symbol="XAUUSD",
        config=config,
        equity=equity,
        equity_history=[],
        positions=pos_list,
        agent_risk_used={},
        agent_daily_risk_used={},
        consecutive_losses={},
        trades_today={},
        spread_bps=1.0,
        daily_loss_pct=None,
        manual_kill_switch=False,
    )


def test_t003_concurrent_proposals_only_one_reservation():
    """Simulate two concurrent proposals: risk gate must grant only one."""
    config = _config()
    p1 = _proposal("XAUUSD", "P-1")
    p2 = _proposal("EURUSD", "P-2")
    v1 = _verdict("P-1")
    v2 = _verdict("P-2")

    # First proposal: no open positions → approved.
    r1 = evaluate_global_risk(p1, v1, _risk_ctx(config, equity=10.0, positions=0))
    assert r1.approved is True, f"First proposal should be approved: {r1.reasons}"

    # Second proposal evaluated concurrently (same equity, now one position open).
    # The risk gate sees one open position and max_open_positions=1 → reject.
    r2 = evaluate_global_risk(p2, v2, _risk_ctx(config, equity=10.0, positions=1))
    assert r2.approved is False, f"Second proposal should be rejected: {r2.reasons}"
    assert any("max_open_positions" in str(r).lower() for r in r2.reasons), r2.reasons
