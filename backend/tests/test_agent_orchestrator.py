from __future__ import annotations

from datetime import datetime

from backend.agents.base import build_proposal
from backend.agents.orchestrator import (
    AgentUsage,
    OpenPosition,
    OrchestratorContext,
    select_proposal,
)
from backend.domain.agent_models import AgentFeatures, JevVerdict
from backend.domain.models import EngineConfig


def _proposal(
    *,
    agent: str = "scalper",
    timeframe: str = "M1",
    direction: str = "long",
    quality: float = 80.0,
    confidence: float = 0.8,
    minute: int = 0,
    symbol: str = "XAUUSD",
):
    if direction == "long":
        stop_loss, take_profit = 95.0, 115.0
    else:
        stop_loss, take_profit = 105.0, 85.0
    return build_proposal(
        agent=agent,
        symbol=symbol,
        timeframe=timeframe,
        direction=direction,
        entry=100.0,
        stop_loss=stop_loss,
        take_profit=take_profit,
        confidence=confidence,
        quality_score=quality,
        features=AgentFeatures(),
        bar_timestamp=datetime(2026, 1, 5, 8, minute),
    )


def _verdict(
    proposal,
    *,
    probability: float = 0.8,
    recommendation: str = "approve",
) -> JevVerdict:
    return JevVerdict(
        proposal_id=proposal.proposal_id,
        source="deterministic",
        probability=probability,
        confidence=0.8,
        recommendation=recommendation,
        size_multiplier=1.0,
    )


def _context(
    *,
    open_position: OpenPosition | None = None,
    usage: AgentUsage | None = None,
    manual_override_proposal_id: str | None = None,
    **config_overrides,
) -> OrchestratorContext:
    config = EngineConfig(multi_agent_enabled=True, **config_overrides)
    return OrchestratorContext(
        symbol="XAUUSD",
        config=config,
        open_position=open_position,
        usage=usage or AgentUsage(),
        manual_override_proposal_id=manual_override_proposal_id,
    )


def test_no_eligible_proposals_returns_none() -> None:
    proposal = _proposal(quality=20.0, confidence=0.2)
    decision = select_proposal([proposal], [_verdict(proposal, probability=0.1)], _context())

    assert decision.selected is None
    assert decision.reasons == ["no_eligible_proposals"]
    assert len(decision.rejected) == 1
    assert "below_agent_quality" in decision.rejected[0]["reasons"]
    assert "below_agent_confidence" in decision.rejected[0]["reasons"]
    assert "below_jev_probability" in decision.rejected[0]["reasons"]


def test_filters_disabled_agent_reject_verdict_and_missing_verdict() -> None:
    disabled = _proposal()
    decision = select_proposal(
        [disabled],
        [_verdict(disabled)],
        _context(agent_enabled={"scalper": False, "day_trader": True, "swing": True}),
    )
    assert decision.selected is None
    assert "agent_disabled" in decision.rejected[0]["reasons"]

    rejected_verdict = _proposal()
    decision = select_proposal(
        [rejected_verdict],
        [_verdict(rejected_verdict, recommendation="reject")],
        _context(),
    )
    assert decision.selected is None
    assert "jev_rejected" in decision.rejected[0]["reasons"]

    missing = _proposal()
    decision = select_proposal([missing], [], _context())
    assert decision.selected is None
    assert "missing_jev_verdict" in decision.rejected[0]["reasons"]


def test_filters_daily_and_concurrent_caps() -> None:
    proposal = _proposal()
    decision = select_proposal(
        [proposal],
        [_verdict(proposal)],
        _context(usage=AgentUsage(trades_today={"scalper": 10})),
    )
    assert decision.selected is None
    assert "daily_trade_cap" in decision.rejected[0]["reasons"]

    decision = select_proposal(
        [proposal],
        [_verdict(proposal)],
        _context(usage=AgentUsage(open_positions={"scalper": 1})),
    )
    assert decision.selected is None
    assert "agent_concurrent_cap" in decision.rejected[0]["reasons"]


def test_filters_symbol_mismatch() -> None:
    proposal = _proposal(symbol="EURUSD")
    decision = select_proposal([proposal], [_verdict(proposal)], _context())

    assert decision.selected is None
    assert "symbol_mismatch" in decision.rejected[0]["reasons"]


def test_three_eligible_proposals_select_one_and_audit_two() -> None:
    swing = _proposal(agent="swing", timeframe="H4")
    day = _proposal(agent="day_trader", timeframe="M15", minute=1)
    scalper = _proposal(agent="scalper", timeframe="M1", minute=2)
    decision = select_proposal(
        [scalper, day, swing],
        [_verdict(scalper), _verdict(day), _verdict(swing)],
        _context(),
    )

    assert decision.selected is not None
    assert decision.selected.agent == "swing"
    assert decision.selected.timeframe == "H4"
    assert len(decision.rejected) == 2
    reasons = {item["agent"]: item["reasons"] for item in decision.rejected}
    assert reasons["day_trader"] == ["lower_priority_same_direction"]
    assert reasons["scalper"] == ["lower_priority_same_direction"]


def test_conflicting_lower_timeframe_is_rejected() -> None:
    swing = _proposal(agent="swing", timeframe="H4", direction="long")
    day = _proposal(agent="day_trader", timeframe="M15", direction="short", minute=1)
    decision = select_proposal(
        [day, swing],
        [_verdict(day), _verdict(swing)],
        _context(),
    )

    assert decision.selected is not None
    assert decision.selected.agent == "swing"
    assert decision.rejected[0]["agent"] == "day_trader"
    assert decision.rejected[0]["reasons"] == ["conflict_with_higher_timeframe"]


def test_tie_breaker_uses_quality_confidence_and_jev_probability() -> None:
    lower_quality = _proposal(quality=75.0, minute=0)
    higher_quality = _proposal(quality=85.0, minute=1)
    decision = select_proposal(
        [lower_quality, higher_quality],
        [_verdict(lower_quality), _verdict(higher_quality)],
        _context(),
    )
    assert decision.selected is not None
    assert decision.selected.proposal_id == higher_quality.proposal_id

    lower_confidence = _proposal(confidence=0.7, minute=0)
    higher_confidence = _proposal(confidence=0.9, minute=1)
    decision = select_proposal(
        [lower_confidence, higher_confidence],
        [_verdict(lower_confidence), _verdict(higher_confidence)],
        _context(),
    )
    assert decision.selected is not None
    assert decision.selected.proposal_id == higher_confidence.proposal_id

    lower_probability = _proposal(minute=0)
    higher_probability = _proposal(minute=1)
    decision = select_proposal(
        [lower_probability, higher_probability],
        [
            _verdict(lower_probability, probability=0.7),
            _verdict(higher_probability, probability=0.9),
        ],
        _context(),
    )
    assert decision.selected is not None
    assert decision.selected.proposal_id == higher_probability.proposal_id


def test_open_position_same_direction_rules() -> None:
    lower = _proposal(agent="scalper", timeframe="M1")
    decision = select_proposal(
        [lower],
        [_verdict(lower)],
        _context(
            open_position=OpenPosition(
                symbol="XAUUSD",
                direction="long",
                timeframe="H4",
                agent="swing",
            )
        ),
    )
    assert decision.selected is None
    assert decision.conflict == "lower_timeframe_same_direction"

    higher = _proposal(agent="swing", timeframe="H4")
    decision = select_proposal(
        [higher],
        [_verdict(higher)],
        _context(
            open_position=OpenPosition(
                symbol="XAUUSD",
                direction="long",
                timeframe="M1",
                agent="scalper",
            )
        ),
    )
    assert decision.selected is not None
    assert decision.selected.agent == "swing"


def test_open_position_opposite_direction_rules() -> None:
    not_higher = _proposal(agent="day_trader", timeframe="M15", direction="short")
    decision = select_proposal(
        [not_higher],
        [_verdict(not_higher)],
        _context(
            open_position=OpenPosition(
                symbol="XAUUSD",
                direction="long",
                timeframe="H4",
                agent="swing",
            )
        ),
    )
    assert decision.selected is None
    assert decision.conflict == "opposite_position_not_higher_timeframe"

    weak = _proposal(agent="swing", timeframe="H4", direction="long", quality=70.0)
    decision = select_proposal(
        [weak],
        [_verdict(weak, probability=0.9)],
        _context(
            open_position=OpenPosition(
                symbol="XAUUSD",
                direction="short",
                timeframe="M15",
                agent="day_trader",
            )
        ),
    )
    assert decision.selected is None
    assert decision.conflict == "opposite_position_not_strong_enough"

    strong = _proposal(agent="swing", timeframe="H4", direction="long", quality=80.0)
    decision = select_proposal(
        [strong],
        [_verdict(strong, probability=0.8)],
        _context(
            open_position=OpenPosition(
                symbol="XAUUSD",
                direction="short",
                timeframe="M15",
                agent="day_trader",
            )
        ),
    )
    assert decision.selected is not None
    assert decision.selected.agent == "swing"


def test_scalper_is_blocked_by_opposite_higher_timeframe_position() -> None:
    scalper = _proposal(agent="scalper", timeframe="M1", quality=100.0)
    decision = select_proposal(
        [scalper],
        [_verdict(scalper, probability=0.99)],
        _context(
            open_position=OpenPosition(
                symbol="XAUUSD",
                direction="short",
                timeframe="M15",
                agent="day_trader",
            )
        ),
    )

    assert decision.selected is None
    assert decision.conflict == "scalper_blocked_by_higher_timeframe_position"
    assert decision.rejected[0]["reasons"] == [
        "scalper_blocked_by_higher_timeframe_position"
    ]


def test_manual_override_can_select_a_lower_timeframe() -> None:
    swing = _proposal(agent="swing", timeframe="H4")
    scalper = _proposal(agent="scalper", timeframe="M1", minute=1)

    normal = select_proposal(
        [scalper, swing],
        [_verdict(scalper), _verdict(swing)],
        _context(),
    )
    assert normal.selected is not None
    assert normal.selected.agent == "swing"

    overridden = select_proposal(
        [scalper, swing],
        [_verdict(scalper), _verdict(swing)],
        _context(manual_override_proposal_id=scalper.proposal_id),
    )
    assert overridden.selected is not None
    assert overridden.selected.proposal_id == scalper.proposal_id
    assert "manual_override" in overridden.reasons


def test_decision_id_is_deterministic() -> None:
    swing = _proposal(agent="swing", timeframe="H4")
    day = _proposal(agent="day_trader", timeframe="M15", minute=1)
    proposals = [day, swing]
    verdicts = [_verdict(day), _verdict(swing)]
    context = _context()

    first = select_proposal(proposals, verdicts, context)
    second = select_proposal(proposals, verdicts, context)
    assert first.decision_id == second.decision_id
    assert first.selected is not None and second.selected is not None
    assert first.selected.proposal_id == second.selected.proposal_id
