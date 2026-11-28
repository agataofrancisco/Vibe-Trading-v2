"""Per-symbol daily stop-loss brake and per-trade risk separate from the agent open-risk budget."""

from __future__ import annotations

from backend.agents.risk_gate import PositionRisk, RiskGateContext, evaluate_global_risk
from backend.domain.models import EngineConfig
from backend.tests.adversarial.test_t003 import _proposal, _verdict

FREE = 10_000


def _open_config(**overrides) -> EngineConfig:
    payload = dict(
        default_symbol="XAUUSD",
        default_timeframe="M15",
        risk_per_trade_pct=1.0,
        max_open_positions=FREE,
        max_positions_per_symbol=FREE,
        max_daily_trades=FREE,
        max_daily_stops_per_symbol=5,
        multi_agent_enabled=True,
        agent_enabled={"scalper": True},
        agent_min_quality={"scalper": 50.0},
        agent_min_confidence={"scalper": 0.5},
        agent_trade_risk_pct={"scalper": 1.0},
        agent_risk_budget_pct={"scalper": 100.0},
        agent_daily_risk_budget_pct={"scalper": 100.0},
        agent_max_trades_per_day={"scalper": FREE},
        agent_max_concurrent={"scalper": FREE},
        agent_max_consecutive_losses={"scalper": 0},
        jev_min_probability=0.40,
        max_spread_bps=8.0,
        max_total_exposure_pct=100.0,
        max_correlated_exposure_pct=100.0,
        max_drawdown_from_hwm_pct=100.0,
        daily_loss_limit_pct=50.0,
        kill_switch=False,
    )
    payload.update(overrides)
    return EngineConfig(**payload)


def _ctx(config, *, positions: int = 0, stops_today: int = 0) -> RiskGateContext:
    return RiskGateContext(
        symbol="XAUUSD",
        config=config,
        equity=10.0,
        positions=[
            PositionRisk(symbol="XAUUSD", direction="long", risk_amount=0.1, agent="scalper")
            for _ in range(positions)
        ],
        stops_today=stops_today,
        spread_bps=1.0,
    )


def test_open_profile_allows_many_positions_on_the_same_symbol():
    decision = evaluate_global_risk(_proposal("XAUUSD", "P-9"), _verdict("P-9"), _ctx(_open_config(), positions=8))
    assert decision.approved is True
    assert decision.details["final_risk"] == 0.1  # still 1% of $10 per trade


def test_daily_stop_limit_blocks_new_entries():
    config = _open_config()
    below = evaluate_global_risk(_proposal("XAUUSD", "P-1"), _verdict("P-1"), _ctx(config, stops_today=4))
    at = evaluate_global_risk(_proposal("XAUUSD", "P-2"), _verdict("P-2"), _ctx(config, stops_today=5))
    assert below.approved is True
    assert at.approved is False
    assert "reject:symbol_daily_stop_limit" in at.reasons


def test_daily_stop_limit_zero_is_disabled():
    config = _open_config(max_daily_stops_per_symbol=0)
    decision = evaluate_global_risk(_proposal("XAUUSD", "P-1"), _verdict("P-1"), _ctx(config, stops_today=50))
    assert decision.approved is True


def test_legacy_config_keeps_budget_as_per_trade_risk():
    """Without agent_trade_risk_pct the per-trade risk is the agent budget (unchanged)."""
    config = _open_config(agent_trade_risk_pct=None, agent_risk_budget_pct={"scalper": 1.0})
    decision = evaluate_global_risk(_proposal("XAUUSD", "P-1"), _verdict("P-1"), _ctx(config))
    assert decision.approved is True
    assert decision.details["final_risk"] == 0.1
    second = evaluate_global_risk(_proposal("XAUUSD", "P-2"), _verdict("P-2"), _ctx(config, positions=1))
    assert second.approved is False  # open-risk budget of 1% already used
