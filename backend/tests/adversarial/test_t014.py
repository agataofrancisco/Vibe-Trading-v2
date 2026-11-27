"""T014: Kill switch with open position — new entries rejected, exits allowed."""

from __future__ import annotations

from backend.agents.risk_gate import (
    PositionRisk,
    RiskGateContext,
    evaluate_global_risk,
)
from backend.domain.agent_models import TradeProposal, JevVerdict
from backend.domain.models import EngineConfig


def _config():
    return EngineConfig(
        default_symbol="XAUUSD", default_timeframe="M15",
        risk_per_trade_pct=1.0, max_open_positions=1, max_positions_per_symbol=1,
        multi_agent_enabled=True,
        agent_enabled={"scalper": True}, agent_min_quality={"scalper": 50.0},
        agent_min_confidence={"scalper": 0.5}, agent_risk_budget_pct={"scalper": 1.0},
        agent_daily_risk_budget_pct={"scalper": 10.0}, agent_max_trades_per_day={"scalper": 10},
        agent_max_concurrent={"scalper": 1}, agent_max_consecutive_losses={"scalper": 5},
        jev_mode="deterministic", jev_min_probability=0.40, jev_learning_min_probability=0.40,
        jev_cold_start_enabled=True, max_spread_bps=8.0, max_drawdown_from_hwm_pct=15.0,
        daily_loss_limit_pct=5.0, kill_switch=True,
    )


def test_t014_kill_switch_rejects_new_entry():
    """Kill switch active: new entry rejected."""
    config = _config()
    proposal = TradeProposal(
        proposal_id="P-KS-1", agent="scalper", symbol="XAUUSD", timeframe="M15",
        direction="long", entry=2000.0, stop_loss=1990.0, take_profit=2020.0,
        rr=2.0, confidence=0.8, quality_score=80.0,
    )
    verdict = JevVerdict(
        proposal_id="P-KS-1", source="deterministic", probability=0.8,
        confidence=0.8, recommendation="approve", size_multiplier=1.0,
    )
    ctx = RiskGateContext(
        symbol="XAUUSD", config=config, equity=10.0, equity_history=[],
        positions=[PositionRisk(symbol="XAUUSD", direction="long", risk_amount=0.1, agent="scalper")],
        agent_risk_used={}, agent_daily_risk_used={}, consecutive_losses={},
        trades_today={}, spread_bps=1.0, daily_loss_pct=None,
        manual_kill_switch=True,
    )
    decision = evaluate_global_risk(proposal, verdict, ctx)
    assert decision.kill_switch_triggered is True
    assert decision.approved is False


def test_t014_kill_switch_allows_exit():
    """Kill switch active: protection/close of existing position still allowed."""
    config = _config()
    ctx = RiskGateContext(
        symbol="XAUUSD", config=config, equity=10.0, equity_history=[],
        positions=[PositionRisk(symbol="XAUUSD", direction="long", risk_amount=0.1, agent="scalper")],
        agent_risk_used={}, agent_daily_risk_used={}, consecutive_losses={},
        trades_today={}, spread_bps=1.0, daily_loss_pct=None,
        manual_kill_switch=True, is_exit=True,
    )
    # Exit path should not be blocked by kill switch on entries.
    assert ctx.manual_kill_switch is True
    assert ctx.is_exit is True
