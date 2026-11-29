from __future__ import annotations

from datetime import datetime

import pytest

from backend.agents.base import (
    AgentContext,
    BaseAgent,
    ProposalValidationError,
    build_proposal,
    make_proposal_id,
    validate_proposal,
)
from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import AgentFeatures
from backend.domain.models import EngineConfig


def _proposal(**overrides):
    payload = {
        "agent": "scalper",
        "symbol": "XAUUSD",
        "timeframe": "M5",
        "direction": "long",
        "entry": 2400.0,
        "stop_loss": 2395.0,
        "take_profit": 2410.0,
        "confidence": 0.7,
        "quality_score": 72.0,
        "features": AgentFeatures(),
        "bar_timestamp": datetime(2026, 1, 5, 8, 0),
        "strategy_id": "scalper_price_action",
        "strategy_version": "1.0.0",
    }
    payload.update(overrides)
    return build_proposal(**payload)


def _context(**config_overrides) -> AgentContext:
    config = EngineConfig(multi_agent_enabled=True, **config_overrides)
    return AgentContext(
        symbol="XAUUSD",
        snapshot=MarketSnapshot(symbol="XAUUSD"),
        config=config,
        now=datetime(2026, 1, 5, 8, 0),
    )


class DummyAgent(BaseAgent):
    key = "scalper"
    timeframes = ("M5",)
    default_min_quality = 50.0
    default_min_confidence = 0.5
    cooldown_sec = 60.0

    def __init__(self, proposal=None):
        super().__init__()
        self._proposal = proposal or _proposal()

    def analyze(self, context: AgentContext):
        return self._proposal


def test_build_proposal_computes_rr_and_validates() -> None:
    proposal = _proposal()
    assert proposal.rr == pytest.approx(2.0)
    assert proposal.proposal_id.startswith("prop_")
    validate_proposal(proposal, expected_agent="scalper", min_rr=1.0)


def test_build_proposal_rejects_zero_risk_or_reward() -> None:
    with pytest.raises(ProposalValidationError):
        _proposal(stop_loss=2400.0)
    with pytest.raises(ProposalValidationError):
        _proposal(take_profit=2400.0)


def test_validate_proposal_rejects_rr_mismatch_and_low_rr() -> None:
    proposal = _proposal()
    mismatched = proposal.model_copy(update={"rr": 3.0})
    with pytest.raises(ProposalValidationError, match="does not match"):
        validate_proposal(mismatched, expected_agent="scalper")

    with pytest.raises(ProposalValidationError, match="below the minimum"):
        validate_proposal(proposal, expected_agent="scalper", min_rr=3.0)


def test_validate_proposal_rejects_wrong_agent_and_bad_levels() -> None:
    proposal = _proposal()
    with pytest.raises(ProposalValidationError, match="does not match"):
        validate_proposal(proposal, expected_agent="swing")

    invalid_levels = proposal.model_copy(update={"stop_loss": 2401.0, "rr": 10.0})
    with pytest.raises(ProposalValidationError, match="invalid protective levels"):
        validate_proposal(invalid_levels, expected_agent="scalper")


def test_proposal_id_is_deterministic_and_bar_sensitive() -> None:
    first = make_proposal_id(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M5",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
    )
    second = make_proposal_id(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M5",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
    )
    third = make_proposal_id(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M5",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        bar_timestamp=datetime(2026, 1, 5, 8, 5),
    )
    assert first == second
    assert first != third


def test_base_agent_applies_thresholds_and_disabled_flag() -> None:
    agent = DummyAgent()
    assert agent.propose(_context()) is not None

    too_high = _context(
        agent_min_quality={"scalper": 90.0},
        agent_min_confidence={"scalper": 0.5},
    )
    assert agent.propose(too_high) is None

    disabled = _context(
        agent_enabled={"scalper": False, "day_trader": True, "swing": True},
    )
    assert agent.propose(disabled) is None


def test_base_agent_cooldown_blocks_repeat_emission() -> None:
    agent = DummyAgent()
    context = _context()
    assert agent.propose(context) is not None
    assert agent.propose(context) is None

    agent.reset()
    assert agent.propose(context) is not None
