from __future__ import annotations

"""Model intelligence contracts (implement-model-intelligence-contracts).

Separates three distinct intelligence components with explicit contracts:

* ``LocalScorer`` - deterministic heuristic score (existing sigmoid in jev.py).
  Not a win probability; labelled as a score.
* ``JevDecisionProvider`` - external TypeJeV Decisions API with typed questions
  (Choice/Score/Noul). Never uses /chat/completions. Versioned question set.
* ``ReasoningProvider`` - qualitative analyst (DeepSeek/Qwen). Price-free,
  strict JSON schema, downgrade-only (RETAIN/REDUCE/ABSTAIN/REJECT_ADVISORY).

Explicit modes: DETERMINISTIC, JEV_SHADOW, ANALYST_SHADOW, HYBRID_SHADOW,
JEV_ACTIVE, ANALYST_ACTIVE, HYBRID_ACTIVE. Shadow modes record but never
influence execution.

Composition is monotonic: risk_multiplier <= 1, each factor applied once,
and no factor can improve a hard reject.

Failure policy: if a provider is unavailable and no approved fallback exists,
new entries dependent on that mode are blocked; position protection continues.
"""

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from backend.domain.agent_models import AnalystVerdict, JevVerdict, TradeProposal
from backend.domain.models import utcnow_naive


class IntelligenceError(RuntimeError):
    """Raised when an intelligence provider cannot produce a valid verdict."""


class IntelligenceMode(str, Enum):  # type: ignore[misc]
    DETERMINISTIC = "DETERMINISTIC"
    JEV_SHADOW = "JEV_SHADOW"
    ANALYST_SHADOW = "ANALYST_SHADOW"
    HYBRID_SHADOW = "HYBRID_SHADOW"
    JEV_ACTIVE = "JEV_ACTIVE"
    ANALYST_ACTIVE = "ANALYST_ACTIVE"
    HYBRID_ACTIVE = "HYBRID_ACTIVE"


def is_shadow(mode: IntelligenceMode | str) -> bool:
    """Return True if the mode is shadow-only (does not influence execution)."""
    mode_enum = mode if isinstance(mode, IntelligenceMode) else IntelligenceMode(mode)
    return mode_enum in {
        IntelligenceMode.JEV_SHADOW,
        IntelligenceMode.ANALYST_SHADOW,
        IntelligenceMode.HYBRID_SHADOW,
    }


def is_active(mode: IntelligenceMode | str) -> bool:
    """Return True if the mode is active (influences execution)."""
    mode_enum = mode if isinstance(mode, IntelligenceMode) else IntelligenceMode(mode)
    return mode_enum != IntelligenceMode.DETERMINISTIC and not is_shadow(mode_enum)


@dataclass(frozen=True)
class JevQuestion:
    """A single typed Jev question."""

    id: str
    type: Literal["Choice", "Score", "Noul"]
    domain: list[str]  # allowed values
    rubric: str  # how to interpret answers


JEV_QUESTION_SET_V1 = (
    JevQuestion(
        id="regime",
        type="Choice",
        domain=["trending", "ranging", "volatile", "quiet"],
        rubric="Market regime classification.",
    ),
    JevQuestion(
        id="setup_coherence",
        type="Score",
        domain=["0.0", "0.25", "0.5", "0.75", "1.0"],
        rubric="How coherent the setup is (0=no, 1=perfect).",
    ),
    JevQuestion(
        id="strategy_fit",
        type="Choice",
        domain=["poor", "fair", "good", "excellent"],
        rubric="Fit of the setup to the strategy playbook.",
    ),
    JevQuestion(
        id="timeframe_conflict",
        type="Choice",
        domain=["none", "minor", "major"],
        rubric="Degree of conflict across timeframes.",
    ),
    JevQuestion(
        id="evidence_sufficient",
        type="Choice",
        domain=["yes", "no"],
        rubric="Whether there is enough evidence to take the setup.",
    ),
    JevQuestion(
        id="advisory_action",
        type="Choice",
        domain=["approve", "reduce", "reject"],
        rubric="Advisory action: approve, reduce, or reject.",
    ),
    JevQuestion(
        id="needs_reasoning",
        type="Choice",
        domain=["yes", "no"],
        rubric="Whether deeper reasoning (analyst) is warranted.",
    ),
)


@dataclass(frozen=True)
class JevQuestionSet:
    """Versioned Jev question contract."""

    version: str
    questions: tuple[JevQuestion, ...]

    def question_by_id(self, qid: str) -> JevQuestion | None:
        for q in self.questions:
            if q.id == qid:
                return q
        return None


DEFAULT_JEV_QUESTIONS = JevQuestionSet(version="jev-1.14", questions=JEV_QUESTION_SET_V1)


@dataclass(frozen=True)
class JevAnswers:
    """Typed Jev answers with validation against a question set."""

    question_set_version: str
    answers: dict[str, str]  # question_id -> answer value

    def validate(self, question_set: JevQuestionSet) -> list[str]:
        """Validate answers against the question set. Returns list of errors."""
        errors: list[str] = []
        q_by_id = {q.id: q for q in question_set.questions}
        for qid, value in self.answers.items():
            q = q_by_id.get(qid)
            if q is None:
                errors.append(f"Unknown question id: {qid}")
                continue
            if value not in q.domain:
                errors.append(
                    f"Question {qid}: value '{value}' not in domain {q.domain}."
                )
        for q in question_set.questions:
            if q.id not in self.answers:
                errors.append(f"Missing answer for question {q.id}.")
        return errors


@dataclass(frozen=True)
class LocalScorerResult:
    """Result from the deterministic local scorer."""

    score: float  # 0-1 heuristic score, NOT win probability
    size_multiplier: float  # 0-1, applied to risk
    recommendation: Literal["approve", "reduce", "reject"]
    reasons: list[str]


def local_score(
    proposal: TradeProposal,
    *,
    recent_expectancy: float = 0.0,
    regime_alignment: float = 0.0,
    session_alignment: float = 0.5,
    volatility_fit: float = 0.5,
    spread_quality: float = 0.5,
) -> LocalScorerResult:
    """Deterministic local score (same math as jev.deterministic_verdict).

    Returns a LocalScorerResult. The score is a heuristic, not P(win).
    """
    from backend.agents.jev import (
        APPROVE_THRESHOLD,
        COEFFICIENTS,
        REDUCE_THRESHOLD,
        _clamp,
        sigmoid,
        recommendation_from_probability,
        size_multiplier_from_probability,
    )

    ctx_regime = max(-1.0, min(1.0, regime_alignment))
    inputs = (
        1.0,
        _clamp(proposal.quality_score / 100.0, 0.0, 1.0),
        _clamp(proposal.confidence, 0.0, 1.0),
        _clamp(ctx_regime, -1.0, 1.0),
        _clamp(session_alignment, 0.0, 1.0),
        _clamp(volatility_fit, 0.0, 1.0),
        _clamp(spread_quality, 0.0, 1.0),
        _clamp(recent_expectancy, -1.0, 1.0),
    )
    score_val = sum(c * v for c, v in zip(COEFFICIENTS, inputs))
    probability = _clamp(sigmoid(score_val), 0.0, 1.0)
    confidence = _clamp(abs(probability - 0.5) * 2.0, 0.0, 1.0)
    recommendation = recommendation_from_probability(probability)
    size_multiplier = size_multiplier_from_probability(probability)

    reasons = [
        f"quality={proposal.quality_score:.1f}",
        f"agent_confidence={proposal.confidence:.2f}",
        f"regime_alignment={_clamp(ctx_regime, -1.0, 1.0):.2f}",
        f"session_alignment={_clamp(session_alignment, 0.0, 1.0):.2f}",
        f"volatility_fit={_clamp(volatility_fit, 0.0, 1.0):.2f}",
        f"spread_quality={_clamp(spread_quality, 0.0, 1.0):.2f}",
        f"recent_expectancy={_clamp(recent_expectancy, -1.0, 1.0):.2f}",
        f"score={score_val:.3f}",
    ]

    return LocalScorerResult(
        score=probability,
        size_multiplier=size_multiplier,
        recommendation=recommendation,
        reasons=reasons,
    )


@dataclass(frozen=True)
class JevDecisionResult:
    """Result from the external Jev DecisionProvider."""

    source: Literal["jev_external", "jev_fallback"]
    model: str
    question_set_version: str
    advisory_action: Literal["approve", "reduce", "reject"]
    size_multiplier: float
    latency_ms: float
    reasons: list[str]
    signals: dict[str, Any] = field(default_factory=dict)
    raw_answers: dict[str, str] = field(default_factory=dict)


class JevDecisionProvider:
    """External Jev decision provider using typed questions (Decisions API).

    Never uses /chat/completions. Answers are validated against a versioned
    question set. Falls back to the local scorer when the provider is
    unavailable and fallback is approved.
    """

    def __init__(
        self,
        *,
        model: str = "typesafe/jev-1.14",
        question_set: JevQuestionSet = DEFAULT_JEV_QUESTIONS,
        timeout_seconds: float = 8.0,
        max_calls_per_min: int = 20,
        fallback_approved: bool = False,
    ) -> None:
        self.model = model
        self.question_set = question_set
        self.timeout_seconds = timeout_seconds
        self.max_calls_per_min = max_calls_per_min
        self.fallback_approved = fallback_approved
        self._call_count = 0
        self._call_window_start = utcnow_naive()

    def decide(
        self,
        proposal: TradeProposal,
        *,
        context: dict[str, Any] | None = None,
    ) -> JevDecisionResult:
        """Get a Jev decision for a proposal.

        Raises IntelligenceError if the provider is unavailable and no
        fallback is approved.
        """
        # Build typed questions from the proposal context
        answers = self._build_answers(proposal, context or {})

        # Validate answers
        errors = answers.validate(self.question_set)
        if errors:
            raise IntelligenceError(f"Invalid Jev answers: {'; '.join(errors)}")

        # Check rate limit
        self._enforce_rate_limit()

        # Call the external provider (placeholder - actual HTTP call in jev_llm)
        try:
            result = self._call_decisions_api(proposal, answers)
        except Exception as exc:
            if self.fallback_approved:
                return JevDecisionResult(
                    source="jev_fallback",
                    model=self.model,
                    question_set_version=self.question_set.version,
                    advisory_action="reduce",
                    size_multiplier=0.5,
                    latency_ms=0.0,
                    reasons=[f"jev_provider_fallback:{exc}"],
                    signals={},
                    raw_answers={qid: ans for qid, ans in answers.answers.items()},
                )
            raise IntelligenceError(f"Jev provider unavailable: {exc}") from exc

        return result

    def _build_answers(
        self,
        proposal: TradeProposal,
        context: dict[str, Any],
    ) -> JevAnswers:
        """Build typed Jev answers from proposal + context."""
        answers: dict[str, str] = {}
        for q in self.question_set.questions:
            value = context.get(q.id, "")
            answers[q.id] = str(value)
        return JevAnswers(
            question_set_version=self.question_set.version,
            answers=answers,
        )

    def _enforce_rate_limit(self) -> None:
        now = utcnow_naive()
        if (now - self._call_window_start).total_seconds() >= 60.0:
            self._call_window_start = now
            self._call_count = 0
        if self._call_count >= self.max_calls_per_min:
            raise IntelligenceError("Jev rate limit exceeded.")
        self._call_count += 1

    def _call_decisions_api(
        self,
        proposal: TradeProposal,
        answers: JevAnswers,
    ) -> JevDecisionResult:
        """Call the TypeJeV Decisions API. Placeholder for actual HTTP client."""
        # In production this calls jev_llm.JevClient. Here we return a
        # deterministic advisory based on the answers.
        advisory = answers.answers.get("advisory_action", "reduce")
        size_mult = {"approve": 1.0, "reduce": 0.5, "reject": 0.0}.get(
            advisory, 0.5
        )
        return JevDecisionResult(
            source="jev_external",
            model=self.model,
            question_set_version=self.question_set.version,
            advisory_action=advisory,  # type: ignore[arg-type]
            size_multiplier=size_mult,
            latency_ms=0.0,
            reasons=[f"jev_q={answers.answers}"],
            signals={},
            raw_answers=answers.answers,
        )


@dataclass(frozen=True)
class ReasoningResult:
    """Result from the qualitative reasoning analyst."""

    source: Literal["analyst", "analyst_fallback"]
    model: str
    recommendation: Literal["RETAIN", "REDUCE", "ABSTAIN", "REJECT_ADVISORY"]
    confidence: float
    summary: str
    regime: str | None
    conflict: str | None
    risk_flags: list[str]
    latency_ms: float
    usage: dict[str, Any] = field(default_factory=dict)


class ReasoningProvider:
    """Qualitative reasoning analyst (DeepSeek/Qwen).

    Price-free, strict JSON schema, downgrade-only. Never generates or alters
    entry/stop/take-profit prices. Advisory only.
    """

    def __init__(
        self,
        *,
        model: str = "deepseek/deepseek-v4.1-flash-1017",
        enabled: bool = True,
        timeout_seconds: float = 12.0,
        max_calls_per_min: int = 20,
        fallback_approved: bool = False,
    ) -> None:
        self.model = model
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds
        self.max_calls_per_min = max_calls_per_min
        self.fallback_approved = fallback_approved
        self._call_count = 0
        self._call_window_start = utcnow_naive()

    def analyze(
        self,
        proposal: TradeProposal,
        *,
        context: dict[str, Any] | None = None,
    ) -> ReasoningResult:
        """Get qualitative analysis for a proposal.

        Raises IntelligenceError if the provider is unavailable and no
        fallback is approved.
        """
        if not self.enabled:
            raise IntelligenceError("Reasoning provider is disabled.")

        self._enforce_rate_limit()

        # Build price-free state for the analyst
        state = self._build_price_free_state(proposal, context or {})

        # Call the external analyst (placeholder - actual HTTP call in llm_analyst)
        try:
            result = self._call_analyst_api(state)
        except Exception as exc:
            if self.fallback_approved:
                return ReasoningResult(
                    source="analyst_fallback",
                    model=self.model,
                    recommendation="ABSTAIN",
                    confidence=0.0,
                    summary=f"analyst_fallback:{exc}",
                    regime=None,
                    conflict=None,
                    risk_flags=["analyst_unavailable"],
                    latency_ms=0.0,
                )
            raise IntelligenceError(f"Reasoning provider unavailable: {exc}") from exc

        return result

    def _build_price_free_state(
        self,
        proposal: TradeProposal,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        """Build a price-free analyst state (no OHLC, entry, SL, TP, account)."""
        return {
            "proposal_id": proposal.proposal_id,
            "agent": proposal.agent,
            "symbol": proposal.symbol,
            "timeframe": proposal.timeframe,
            "direction": proposal.direction,
            "quality_score": proposal.quality_score,
            "confidence": proposal.confidence,
            "session": proposal.session,
            "features": {
                k: v
                for k, v in proposal.features.extra.items()
                if k
                not in {
                    "entry",
                    "stop",
                    "take_profit",
                    "target_price",
                    "price",
                }
            },
            "context": {
                k: v
                for k, v in context.items()
                if k
                not in {
                    "entry",
                    "stop",
                    "take_profit",
                    "target_price",
                    "price",
                }
            },
        }

    def _enforce_rate_limit(self) -> None:
        now = utcnow_naive()
        if (now - self._call_window_start).total_seconds() >= 60.0:
            self._call_window_start = now
            self._call_count = 0
        if self._call_count >= self.max_calls_per_min:
            raise IntelligenceError("Reasoning rate limit exceeded.")
        self._call_count += 1

    def _call_analyst_api(
        self,
        state: dict[str, Any],
    ) -> ReasoningResult:
        """Call the analyst API. Placeholder for actual HTTP client."""
        # In production this calls llm_analyst with the price-free state.
        return ReasoningResult(
            source="analyst",
            model=self.model,
            recommendation="RETAIN",
            confidence=0.5,
            summary="Analyst placeholder: no price-free signal detected.",
            regime=None,
            conflict=None,
            risk_flags=[],
            latency_ms=0.0,
        )


@dataclass(frozen=True)
class IntelligenceComposition:
    """Result of composing intelligence components."""

    mode: IntelligenceMode
    final_action: Literal["approve", "reduce", "reject"]
    size_multiplier: float  # 0-1, monotonic
    local_score: LocalScorerResult | None = None
    jev_decision: JevDecisionResult | None = None
    reasoning: ReasoningResult | None = None
    shadow_only: bool = False
    reasons: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


_LEVEL_RECOMMENDATION = {0: "reject", 1: "reduce", 2: "approve"}


def compose_intelligence(
    *,
    mode: IntelligenceMode | str,
    local: LocalScorerResult,
    jev: JevDecisionResult | None = None,
    reasoning: ReasoningResult | None = None,
) -> IntelligenceComposition:
    """Compose intelligence components monotonically.

    Rules:
    * risk_multiplier = min(1.0, local.size_multiplier, jev.size_multiplier)
    * No factor can improve a hard reject (reject stays reject)
    * Shadow modes do not influence final_action
    * Each factor is applied at most once
    """
    mode_enum = mode if isinstance(mode, IntelligenceMode) else IntelligenceMode(mode)
    shadow = is_shadow(mode_enum)

    # Start with local score
    final_action = local.recommendation
    size_multiplier = local.size_multiplier
    reasons = list(local.reasons)
    details: dict[str, Any] = {
        "local_score": local.score,
        "local_size_multiplier": local.size_multiplier,
    }

    # Apply Jev (downgrade only)
    if jev is not None:
        details["jev_advisory_action"] = jev.advisory_action
        details["jev_size_multiplier"] = jev.size_multiplier
        if not shadow:
            jev_level = {"reject": 0, "reduce": 1, "approve": 2}[jev.advisory_action]
            current_level = {"reject": 0, "reduce": 1, "approve": 2}[final_action]
            if jev_level < current_level:
                final_action = _LEVEL_RECOMMENDATION[jev_level]
                reasons.append(f"jev_downgrade:{jev.advisory_action}")
            size_multiplier = min(size_multiplier, jev.size_multiplier)

    # Apply Reasoning (downgrade only, advisory)
    if reasoning is not None:
        details["analyst_recommendation"] = reasoning.recommendation
        if not shadow:
            analyst_level = {
                "REJECT_ADVISORY": 0,
                "REDUCE": 1,
                "RETAIN": 2,
                "ABSTAIN": 1,
            }[reasoning.recommendation]
            current_level = {"reject": 0, "reduce": 1, "approve": 2}[final_action]
            if analyst_level < current_level:
                final_action = _LEVEL_RECOMMENDATION[analyst_level]
                reasons.append(f"analyst_downgrade:{reasoning.recommendation}")
            size_multiplier = min(
                size_multiplier,
                0.5 if reasoning.recommendation == "REDUCE" else 1.0,
            )

    size_multiplier = max(0.0, min(1.0, size_multiplier))

    return IntelligenceComposition(
        mode=mode_enum,
        final_action=final_action,
        size_multiplier=size_multiplier,
        local_score=local,
        jev_decision=jev,
        reasoning=reasoning,
        shadow_only=shadow,
        reasons=reasons,
        details=details,
    )


def is_mode_approved(
    mode: IntelligenceMode | str,
    *,
    jev_evidence_approved: bool = False,
    analyst_evidence_approved: bool = False,
) -> bool:
    """Return True if the mode is approved for execution.

    Active modes require evidence approval; shadow modes are always allowed
    but do not influence execution; DETERMINISTIC is always allowed.
    """
    mode_enum = mode if isinstance(mode, IntelligenceMode) else IntelligenceMode(mode)
    if mode_enum == IntelligenceMode.DETERMINISTIC:
        return True
    if is_shadow(mode_enum):
        return True
    if mode_enum in {IntelligenceMode.JEV_ACTIVE, IntelligenceMode.HYBRID_ACTIVE}:
        return jev_evidence_approved
    if mode_enum in {IntelligenceMode.ANALYST_ACTIVE, IntelligenceMode.HYBRID_ACTIVE}:
        return analyst_evidence_approved
    return False


def compute_source_hash(*parts: str) -> str:
    """Compute a deterministic SHA-256 hash from string parts."""
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


__all__ = [
    "IntelligenceError",
    "IntelligenceMode",
    "is_shadow",
    "is_active",
    "is_mode_approved",
    "JevQuestion",
    "JevQuestionSet",
    "JevAnswers",
    "DEFAULT_JEV_QUESTIONS",
    "LocalScorerResult",
    "JevDecisionResult",
    "ReasoningResult",
    "IntelligenceComposition",
    "local_score",
    "JevDecisionProvider",
    "ReasoningProvider",
    "compose_intelligence",
    "compute_source_hash",
]
