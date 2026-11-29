from __future__ import annotations

from datetime import datetime

import pytest

from backend.agents.jev import (
    CalibrationTracker,
    JevContext,
    calibration_table,
    compose_hybrid,
    deterministic_verdict,
    evaluate_proposal,
    fallback_verdict,
    size_multiplier_from_probability,
)
from backend.agents.base import build_proposal
from backend.domain.agent_models import AgentFeatures, JevVerdict


def _proposal(*, quality: float = 70.0, confidence: float = 0.7):
    return build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M5",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        confidence=confidence,
        quality_score=quality,
        features=AgentFeatures(),
        bar_timestamp=datetime(2026, 1, 5, 8, 0),
    )


def _ctx(**overrides) -> JevContext:
    payload = {
        "regime_alignment": 0.5,
        "session_alignment": 1.0,
        "volatility_fit": 1.0,
        "spread_quality": 1.0,
        "recent_expectancy": 0.0,
        "regime": "trending",
    }
    payload.update(overrides)
    return JevContext(**payload)


def test_deterministic_probability_is_monotonic_in_quality_and_confidence() -> None:
    low_quality = deterministic_verdict(_proposal(quality=40.0), _ctx())
    high_quality = deterministic_verdict(_proposal(quality=80.0), _ctx())
    assert high_quality.probability > low_quality.probability

    low_confidence = deterministic_verdict(_proposal(confidence=0.4), _ctx())
    high_confidence = deterministic_verdict(_proposal(confidence=0.8), _ctx())
    assert high_confidence.probability > low_confidence.probability
    assert high_quality.score_semantics == "heuristic_decision_score"
    assert high_quality.is_calibrated_probability is False
    assert high_quality.decision_score == high_quality.probability


def test_deterministic_thresholds_and_size_multipliers() -> None:
    approve = deterministic_verdict(
        _proposal(quality=95.0, confidence=0.95),
        _ctx(regime_alignment=1.0, recent_expectancy=0.5),
    )
    assert approve.recommendation == "approve"
    assert approve.size_multiplier == 1.0

    reduce = deterministic_verdict(
        _proposal(quality=60.0, confidence=0.55),
        _ctx(regime_alignment=0.0),
    )
    assert reduce.recommendation == "reduce"
    assert reduce.size_multiplier == 0.5

    reject = deterministic_verdict(
        _proposal(quality=20.0, confidence=0.2),
        _ctx(
            regime_alignment=-0.5,
            session_alignment=0.0,
            volatility_fit=0.0,
            spread_quality=0.0,
            recent_expectancy=-0.5,
        ),
    )
    assert reject.recommendation == "reject"
    assert reject.size_multiplier == 0.0
    assert size_multiplier_from_probability(0.0) == 0.0


def test_fallback_preserves_deterministic_decision() -> None:
    deterministic = deterministic_verdict(_proposal(), _ctx())
    fallback = fallback_verdict(deterministic, "timeout")
    assert fallback.source == "fallback"
    assert fallback.probability == deterministic.probability
    assert fallback.recommendation == deterministic.recommendation
    assert "llm_fallback:timeout" in fallback.reasons


def test_hybrid_composition_and_strong_disagreement() -> None:
    proposal = _proposal()
    deterministic = deterministic_verdict(proposal, _ctx())
    llm = JevVerdict(
        proposal_id=proposal.proposal_id,
        source="llm",
        probability=deterministic.probability - 0.1,
        confidence=0.6,
        recommendation="approve",
        size_multiplier=1.0,
        model="test-model",
    )
    hybrid = compose_hybrid(deterministic, llm)
    assert hybrid.source == "hybrid"
    assert hybrid.probability == pytest.approx(
        0.7 * deterministic.probability + 0.3 * llm.probability
    )
    assert hybrid.model == "test-model"
    assert "entry" not in hybrid.model_dump()

    conflicting = JevVerdict(
        proposal_id=proposal.proposal_id,
        source="llm",
        probability=0.05,
        confidence=0.9,
        recommendation="reject",
        size_multiplier=0.0,
    )
    preserved = compose_hybrid(deterministic, conflicting)
    assert preserved.probability == deterministic.probability
    assert preserved.conflict.startswith("strong_disagreement")
    assert "llm_disagreement_preserved_deterministic" in preserved.reasons


def test_hybrid_rejects_mismatched_proposal_ids() -> None:
    first = deterministic_verdict(_proposal(), _ctx())
    second = JevVerdict(
        proposal_id="other",
        source="llm",
        probability=0.5,
        confidence=0.5,
    )
    with pytest.raises(ValueError):
        compose_hybrid(first, second)


def test_evaluate_proposal_modes_and_fallbacks() -> None:
    proposal = _proposal()
    deterministic = evaluate_proposal(proposal, _ctx(), mode="deterministic")
    assert deterministic.source == "deterministic"

    class FakeClient:
        def __init__(self, verdict):
            self.verdict = verdict
            self.calls = 0

        def evaluate(self, proposal, context):
            self.calls += 1
            return self.verdict

    llm_verdict = JevVerdict(
        proposal_id=proposal.proposal_id,
        source="llm",
        probability=0.7,
        confidence=0.6,
        recommendation="approve",
        size_multiplier=1.0,
        model="fake",
    )
    assert evaluate_proposal(
        proposal,
        _ctx(),
        mode="llm",
        llm_client=FakeClient(llm_verdict),
    ).source == "llm"

    hybrid = evaluate_proposal(
        proposal,
        _ctx(),
        mode="hybrid",
        llm_client=FakeClient(llm_verdict),
    )
    assert hybrid.source == "hybrid"

    fallback = evaluate_proposal(
        proposal,
        _ctx(),
        mode="hybrid",
        llm_client=FakeClient(None),
    )
    assert fallback.source == "fallback"

    unavailable = evaluate_proposal(proposal, _ctx(), mode="llm", llm_client=None)
    assert unavailable.source == "fallback"

    with pytest.raises(ValueError):
        evaluate_proposal(proposal, _ctx(), mode="unknown")


def test_calibration_brier_and_advisory_mode() -> None:
    tracker = CalibrationTracker()
    tracker.record(agent="scalper", source="deterministic", probability=0.8, outcome=True)
    tracker.record(agent="scalper", source="deterministic", probability=0.2, outcome=False)
    assert tracker.brier_score(source="deterministic") == pytest.approx(0.04)

    tracker.record(agent="scalper", source="llm", probability=0.5, outcome=True)
    assert tracker.brier_score(source="llm") == pytest.approx(0.25)
    assert tracker.summary()["count"] == 3
    assert tracker.llm_is_advisory_only(min_samples=1) is True

    for _ in range(50):
        tracker.record(
            agent="scalper",
            source="deterministic",
            probability=0.9,
            outcome=True,
        )
        tracker.record(
            agent="scalper",
            source="llm",
            probability=0.5,
            outcome=True,
        )
    assert tracker.llm_is_advisory_only(min_samples=50) is True

    better = CalibrationTracker()
    for _ in range(50):
        better.record(
            agent="swing",
            source="deterministic",
            probability=0.5,
            outcome=True,
        )
        better.record(
            agent="swing",
            source="llm",
            probability=0.9,
            outcome=True,
        )
    assert better.llm_is_advisory_only(min_samples=50) is False


def test_calibration_table_groups_probabilities() -> None:
    tracker = CalibrationTracker()
    tracker.record(agent="scalper", source="deterministic", probability=0.8, outcome=True)
    tracker.record(agent="scalper", source="deterministic", probability=0.8, outcome=False)
    tracker.record(agent="scalper", source="deterministic", probability=0.2, outcome=False)

    table = calibration_table(tracker.records())
    assert table[8]["count"] == 2.0
    assert table[8]["hit_rate"] == pytest.approx(0.5)
    assert table[2]["count"] == 1.0
    assert table[2]["hit_rate"] == pytest.approx(0.0)
