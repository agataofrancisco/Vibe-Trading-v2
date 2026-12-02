"""Research backtests run without open-position count caps; production keeps them."""

from __future__ import annotations

from datetime import datetime

from backend.agents.base import build_proposal
from backend.agents.risk_gate import PositionRisk, RiskGateContext, evaluate_global_risk
from backend.domain.agent_models import AgentFeatures, JevVerdict
from backend.domain.models import EngineConfig
from backend.research.pipeline_backtest_cli import build_parser, remove_position_caps


def _proposal():
    return build_proposal(
        agent="day_trader", symbol="EURUSD", timeframe="M15", direction="long",
        entry=1.1000, stop_loss=1.0990, take_profit=1.1025, confidence=0.8,
        quality_score=80.0, features=AgentFeatures(), bar_timestamp=datetime(2026, 1, 5, 9, 0),
    )


def _evaluate(config: EngineConfig, open_positions: int):
    proposal = _proposal()
    verdict = JevVerdict(
        proposal_id=proposal.proposal_id, probability=0.9, confidence=0.9,
        recommendation="approve", size_multiplier=1.0,
    )
    positions = [
        PositionRisk(symbol="EURUSD", direction="long", risk_amount=1_000.0, agent="day_trader")
        for _ in range(open_positions)
    ]
    return evaluate_global_risk(
        proposal, verdict,
        RiskGateContext(symbol="EURUSD", config=config, equity=100_000.0, positions=positions, spread_bps=1.0),
    )


def test_production_defaults_still_cap_open_positions() -> None:
    decision = _evaluate(EngineConfig(multi_agent_enabled=True, kill_switch=False), open_positions=1)
    assert decision.approved is False


def test_research_profile_allows_many_open_positions_at_same_trade_risk() -> None:
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    profile = remove_position_caps(config, ["day_trader"])
    decision = _evaluate(config, open_positions=5)
    assert decision.approved is True, decision.reasons
    # Per-trade risk is unchanged (1% of equity); only the caps are gone.
    assert profile["trade_risk_pct"] == {"day_trader": 1.0}
    assert decision.details["final_risk"] == 1_000.0


def test_exposure_limit_remains_the_safety_brake() -> None:
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    remove_position_caps(config, ["day_trader"])
    decision = _evaluate(config, open_positions=15)  # 15% correlated exposure already open
    assert decision.approved is False


def test_caps_removed_by_default_and_restorable() -> None:
    assert build_parser().parse_args([]).keep_position_caps is False
    assert build_parser().parse_args(["--keep-position-caps"]).keep_position_caps is True


def test_research_profile_turns_off_loss_streak_pause() -> None:
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    assert config.agent_max_consecutive_losses["day_trader"] == 3
    profile = remove_position_caps(config, ["day_trader"])
    assert profile["loss_streak_pause"] == "off"
    proposal = _proposal()
    verdict = JevVerdict(
        proposal_id=proposal.proposal_id, probability=0.9, confidence=0.9,
        recommendation="approve", size_multiplier=1.0,
    )
    decision = evaluate_global_risk(
        proposal, verdict,
        RiskGateContext(symbol="EURUSD", config=config, equity=100_000.0, positions=[],
                        spread_bps=1.0, consecutive_losses={"day_trader": 7}),
    )
    assert decision.approved is True, decision.reasons
