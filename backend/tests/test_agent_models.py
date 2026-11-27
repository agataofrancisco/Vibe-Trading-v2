from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.domain.agent_models import (
    AgentCycleResult,
    AgentFeatures,
    GlobalRiskDecision,
    JevVerdict,
    OrchestratorDecision,
    TradeProposal,
)


def _proposal(**overrides):
    payload = {
        "proposal_id": "p-1",
        "agent": "scalper",
        "symbol": "XAUUSD",
        "timeframe": "M5",
        "direction": "long",
        "entry": 2400.0,
        "stop_loss": 2395.0,
        "take_profit": 2410.0,
        "rr": 2.0,
        "confidence": 0.7,
        "quality_score": 72.0,
    }
    payload.update(overrides)
    return TradeProposal(**payload)


def test_trade_proposal_accepts_valid_long_and_short() -> None:
    long_proposal = _proposal()
    assert long_proposal.direction == "long"
    assert long_proposal.stop_loss < long_proposal.entry < long_proposal.take_profit

    short_proposal = _proposal(
        proposal_id="p-2",
        direction="short",
        entry=2400.0,
        stop_loss=2405.0,
        take_profit=2390.0,
    )
    assert short_proposal.take_profit < short_proposal.entry < short_proposal.stop_loss


def test_trade_proposal_rejects_invalid_long_levels() -> None:
    with pytest.raises(ValidationError):
        _proposal(stop_loss=2401.0, take_profit=2410.0)

    with pytest.raises(ValidationError):
        _proposal(stop_loss=2395.0, take_profit=2399.0)


def test_trade_proposal_rejects_invalid_short_levels() -> None:
    with pytest.raises(ValidationError):
        _proposal(
            direction="short",
            entry=2400.0,
            stop_loss=2399.0,
            take_profit=2390.0,
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("confidence", -0.01),
        ("confidence", 1.01),
        ("quality_score", -1),
        ("quality_score", 101),
        ("rr", 0),
        ("entry", 0),
        ("stop_loss", 0),
        ("take_profit", 0),
    ],
)
def test_trade_proposal_rejects_out_of_range_values(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        _proposal(**{field: value})


def test_agent_features_defaults_are_empty() -> None:
    features = AgentFeatures()
    assert features.extra == {}
    assert features.atr is None
    assert features.session is None


def test_jev_verdict_bounds_and_defaults() -> None:
    verdict = JevVerdict(proposal_id="p-1", probability=0.6, confidence=0.4)
    assert verdict.recommendation == "approve"
    assert verdict.source == "deterministic"
    assert verdict.size_multiplier == 1.0

    with pytest.raises(ValidationError):
        JevVerdict(proposal_id="p-1", probability=1.2, confidence=0.4)

    with pytest.raises(ValidationError):
        JevVerdict(proposal_id="p-1", probability=0.6, confidence=-0.1)

    with pytest.raises(ValidationError):
        JevVerdict(
            proposal_id="p-1",
            probability=0.6,
            confidence=0.4,
            size_multiplier=1.5,
        )


def test_orchestrator_decision_defaults() -> None:
    decision = OrchestratorDecision(decision_id="d-1", symbol="XAUUSD")
    assert decision.selected is None
    assert decision.rejected == []
    assert decision.reasons == []


def test_global_risk_decision_defaults() -> None:
    decision = GlobalRiskDecision(approved=True)
    assert decision.size_multiplier == 1.0
    assert decision.kill_switch_triggered is False
    assert decision.details == {}


def test_agent_cycle_result_accepts_contracts() -> None:
    proposal = _proposal()
    verdict = JevVerdict(proposal_id=proposal.proposal_id, probability=0.7, confidence=0.6)
    decision = OrchestratorDecision(
        decision_id="d-1",
        symbol=proposal.symbol,
        selected=proposal,
    )
    risk = GlobalRiskDecision(approved=True)
    result = AgentCycleResult(
        symbol=proposal.symbol,
        proposals=[proposal],
        verdicts=[verdict],
        decision=decision,
        risk=risk,
    )
    assert result.action_taken is False
    assert result.decision.selected.proposal_id == "p-1"


def test_trade_proposal_accepts_snapshot_id() -> None:
    proposal = _proposal(snapshot_id="snap-abc123")
    assert proposal.snapshot_id == "snap-abc123"


def test_trade_proposal_accepts_strategy_id_and_version() -> None:
    proposal = _proposal(strategy_id="sma_cross", strategy_version="1.0.0")
    assert proposal.strategy_id == "sma_cross"
    assert proposal.strategy_version == "1.0.0"


def test_trade_proposal_strategy_fields_default_to_none() -> None:
    proposal = _proposal()
    assert proposal.strategy_id is None
    assert proposal.strategy_version is None
