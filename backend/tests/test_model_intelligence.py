"""Tests for model intelligence contracts (implement-model-intelligence-contracts)."""

import pytest

from backend.domain.agent_models import TradeProposal
from backend.services.model_intelligence import (
    DEFAULT_JEV_QUESTIONS,
    IntelligenceComposition,
    IntelligenceError,
    IntelligenceMode,
    JevAnswers,
    JevDecisionProvider,
    JevDecisionResult,
    JevQuestion,
    JevQuestionSet,
    LocalScorerResult,
    ReasoningProvider,
    ReasoningResult,
    compose_intelligence,
    compute_source_hash,
    is_active,
    is_mode_approved,
    is_shadow,
    local_score,
)


_JEV_CONTEXT = {
    "regime": "trending",
    "setup_coherence": "0.75",
    "strategy_fit": "good",
    "timeframe_conflict": "none",
    "evidence_sufficient": "yes",
    "advisory_action": "approve",
    "needs_reasoning": "no",
}


def _make_proposal() -> TradeProposal:
    return TradeProposal(
        proposal_id="p-1",
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M15",
        direction="long",
        entry=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        rr=2.0,
        confidence=0.7,
        quality_score=75.0,
    )


def test_local_score_basic():
    result = local_score(_make_proposal())
    assert 0.0 <= result.score <= 1.0
    assert 0.0 <= result.size_multiplier <= 1.0
    assert result.recommendation in {"approve", "reduce", "reject"}
    assert len(result.reasons) > 0


def test_jev_question_set():
    qs = DEFAULT_JEV_QUESTIONS
    assert qs.version == "jev-1.14"
    assert len(qs.questions) == 7
    q = qs.question_by_id("regime")
    assert q is not None
    assert q.type == "Choice"
    assert "trending" in q.domain


def test_jev_answers_validate():
    qs = DEFAULT_JEV_QUESTIONS
    answers = JevAnswers(
        question_set_version="jev-1.14",
        answers={
            "regime": "trending",
            "setup_coherence": "0.75",
            "strategy_fit": "good",
            "timeframe_conflict": "none",
            "evidence_sufficient": "yes",
            "advisory_action": "approve",
            "needs_reasoning": "no",
        },
    )
    errors = answers.validate(qs)
    assert errors == []


def test_jev_answers_reject_invalid_domain():
    qs = DEFAULT_JEV_QUESTIONS
    answers = JevAnswers(
        question_set_version="jev-1.14",
        answers={
            "regime": "invalid_regime",
            "setup_coherence": "0.75",
            "strategy_fit": "good",
            "timeframe_conflict": "none",
            "evidence_sufficient": "yes",
            "advisory_action": "approve",
            "needs_reasoning": "no",
        },
    )
    errors = answers.validate(qs)
    assert len(errors) > 0


def test_jev_answers_missing_question():
    qs = DEFAULT_JEV_QUESTIONS
    answers = JevAnswers(
        question_set_version="jev-1.14",
        answers={
            "regime": "trending",
        },
    )
    errors = answers.validate(qs)
    assert len(errors) > 0


def test_jev_decision_provider_fallback_not_approved():
    provider = JevDecisionProvider(fallback_approved=False)
    with pytest.raises(IntelligenceError, match="not configured"):
        provider.decide(_make_proposal(), context=_JEV_CONTEXT)


def test_jev_decision_provider_uses_configured_client():
    def client(**_kwargs):
        return JevDecisionResult(
            source="jev_external",
            model="typesafe/jev-1.14",
            question_set_version="jev-1.14",
            advisory_action="approve",
            size_multiplier=1.0,
            latency_ms=5.0,
            reasons=["controlled_client"],
        )

    provider = JevDecisionProvider(fallback_approved=False, client=client)
    result = provider.decide(_make_proposal(), context=_JEV_CONTEXT)
    assert result.source in {"jev_external", "jev_fallback"}
    assert result.advisory_action in {"approve", "reduce", "reject"}


def test_reasoning_provider_disabled():
    provider = ReasoningProvider(enabled=False)
    with pytest.raises(IntelligenceError):
        provider.analyze(_make_proposal())


def test_compose_intelligence_monotonic():
    local = LocalScorerResult(
        score=0.8,
        size_multiplier=1.0,
        recommendation="approve",
        reasons=["local_approve"],
    )
    jev = JevDecisionResult(
        source="jev_external",
        model="typesafe/jev-1.14",
        question_set_version="jev-1.14",
        advisory_action="reject",
        size_multiplier=0.0,
        latency_ms=10.0,
        reasons=["jev_reject"],
    )
    comp = compose_intelligence(
        mode="DETERMINISTIC",
        local=local,
        jev=jev,
    )
    assert comp.final_action == "reject"
    assert comp.size_multiplier == 0.0


def test_compose_intelligence_shadow_does_not_influence():
    local = LocalScorerResult(
        score=0.8,
        size_multiplier=1.0,
        recommendation="approve",
        reasons=["local_approve"],
    )
    jev = JevDecisionResult(
        source="jev_external",
        model="typesafe/jev-1.14",
        question_set_version="jev-1.14",
        advisory_action="reject",
        size_multiplier=0.0,
        latency_ms=10.0,
        reasons=["jev_reject"],
    )
    comp = compose_intelligence(
        mode="JEV_SHADOW",
        local=local,
        jev=jev,
    )
    assert comp.final_action == "approve"
    assert comp.shadow_only is True


def test_compose_intelligence_size_multiplier_monotonic():
    local = LocalScorerResult(
        score=0.8,
        size_multiplier=1.0,
        recommendation="approve",
        reasons=["local"],
    )
    jev = JevDecisionResult(
        source="jev_external",
        model="typesafe/jev-1.14",
        question_set_version="jev-1.14",
        advisory_action="reduce",
        size_multiplier=0.5,
        latency_ms=10.0,
        reasons=["jev_reduce"],
    )
    comp = compose_intelligence(
        mode="JEV_ACTIVE",
        local=local,
        jev=jev,
    )
    assert comp.size_multiplier == 0.5
    assert comp.final_action == "reduce"


def test_is_shadow_and_is_active():
    assert is_shadow("JEV_SHADOW")
    assert is_shadow("ANALYST_SHADOW")
    assert is_shadow("HYBRID_SHADOW")
    assert not is_shadow("DETERMINISTIC")
    assert not is_shadow("JEV_ACTIVE")

    assert is_active("JEV_ACTIVE")
    assert is_active("ANALYST_ACTIVE")
    assert is_active("HYBRID_ACTIVE")
    assert not is_active("DETERMINISTIC")
    assert not is_active("JEV_SHADOW")


def test_is_mode_approved():
    assert is_mode_approved("DETERMINISTIC")
    assert is_mode_approved("JEV_SHADOW")
    assert not is_mode_approved("JEV_ACTIVE", jev_evidence_approved=False)
    assert is_mode_approved("JEV_ACTIVE", jev_evidence_approved=True)
    assert not is_mode_approved("ANALYST_ACTIVE", analyst_evidence_approved=False)
    assert is_mode_approved("ANALYST_ACTIVE", analyst_evidence_approved=True)


def test_compute_source_hash_deterministic():
    h1 = compute_source_hash("a", "b")
    h2 = compute_source_hash("a", "b")
    assert h1 == h2
    assert h1 != compute_source_hash("a", "c")


def test_jev_decision_provider_rate_limit():
    def client(**_kwargs):
        return JevDecisionResult(
            source="jev_external",
            model="typesafe/jev-1.14",
            question_set_version="jev-1.14",
            advisory_action="reduce",
            size_multiplier=0.5,
            latency_ms=1.0,
            reasons=["rate_limit_fixture"],
        )

    provider = JevDecisionProvider(max_calls_per_min=2, client=client)
    provider.decide(_make_proposal(), context=_JEV_CONTEXT)
    provider.decide(_make_proposal(), context=_JEV_CONTEXT)
    with pytest.raises(IntelligenceError):
        provider.decide(_make_proposal(), context=_JEV_CONTEXT)


def test_reasoning_result_price_free():
    result = ReasoningResult(
        source="analyst",
        model="deepseek/deepseek-v4.1-flash-1017",
        recommendation="RETAIN",
        confidence=0.5,
        summary="test",
        regime=None,
        conflict=None,
        risk_flags=[],
        latency_ms=0.0,
    )
    assert result.recommendation in {"RETAIN", "REDUCE", "ABSTAIN", "REJECT_ADVISORY"}
