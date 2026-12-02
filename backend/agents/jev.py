from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

from backend.domain.agent_models import AnalystVerdict, JevVerdict, TradeProposal
from backend.domain.models import EngineConfig, utcnow_naive

# Jev learning store (PostgreSQL / in-memory fallback), imported defensively.
try:  # pragma: no cover - depends on environment
    from backend.agents.jev_db import JevStore  # noqa: F401
except Exception:  # pragma: no cover - depends on environment
    JevStore = None  # type: ignore[assignment, misc]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exponent = math.exp(value)
    return exponent / (1.0 + exponent)


@dataclass(frozen=True)
class JevContext:
    regime_alignment: float = 0.0
    session_alignment: float = 0.5
    volatility_fit: float = 0.5
    spread_quality: float = 0.5
    recent_expectancy: float = 0.0
    regime: str | None = None
    atr_percentile: float | None = None


COEFFICIENTS: tuple[float, ...] = (
    -2.2,  # intercept
    1.5,   # quality score
    1.2,   # agent confidence
    0.5,   # regime alignment
    0.3,   # session alignment
    0.3,   # volatility fit
    0.2,   # spread quality
    0.6,   # recent expectancy (learning from closed outcomes)
)

APPROVE_THRESHOLD = 0.55
REDUCE_THRESHOLD = 0.45


def recommendation_from_probability(probability: float) -> str:
    if probability >= APPROVE_THRESHOLD:
        return "approve"
    if probability >= REDUCE_THRESHOLD:
        return "reduce"
    return "reject"


def size_multiplier_from_probability(probability: float) -> float:
    if probability >= APPROVE_THRESHOLD:
        return 1.0
    if probability >= REDUCE_THRESHOLD:
        return 0.5
    return 0.0


def deterministic_verdict(
    proposal: TradeProposal,
    context: JevContext | None = None,
    *,
    recent_expectancy: float | None = None,
) -> JevVerdict:
    ctx = context or JevContext()
    expectancy = (
        ctx.recent_expectancy if recent_expectancy is None else recent_expectancy
    )
    inputs = (
        1.0,
        _clamp(proposal.quality_score / 100.0, 0.0, 1.0),
        _clamp(proposal.confidence, 0.0, 1.0),
        _clamp(ctx.regime_alignment, -1.0, 1.0),
        _clamp(ctx.session_alignment, 0.0, 1.0),
        _clamp(ctx.volatility_fit, 0.0, 1.0),
        _clamp(ctx.spread_quality, 0.0, 1.0),
        _clamp(expectancy, -1.0, 1.0),
    )
    score = sum(coefficient * value for coefficient, value in zip(COEFFICIENTS, inputs))
    probability = _clamp(sigmoid(score), 0.0, 1.0)
    confidence = _clamp(abs(probability - 0.5) * 2.0, 0.0, 1.0)
    recommendation = recommendation_from_probability(probability)
    return JevVerdict(
        proposal_id=proposal.proposal_id,
        source="deterministic",
        probability=probability,
        score_semantics="heuristic_decision_score",
        confidence=confidence,
        regime=ctx.regime,
        recommendation=recommendation,
        size_multiplier=size_multiplier_from_probability(probability),
        reasons=[
            f"quality={proposal.quality_score:.1f}",
            f"agent_confidence={proposal.confidence:.2f}",
            f"regime_alignment={ctx.regime_alignment:.2f}",
            f"session_alignment={ctx.session_alignment:.2f}",
            f"volatility_fit={ctx.volatility_fit:.2f}",
            f"spread_quality={ctx.spread_quality:.2f}",
            f"recent_expectancy={expectancy:.2f}",
            f"heuristic_decision_score={score:.3f}",
        ],
        latency_ms=0.0,
    )


def fallback_verdict(deterministic: JevVerdict, reason: str, detail: str | None = None) -> JevVerdict:
    extra = [f"llm_fallback_detail:{detail}"] if detail else []
    return deterministic.model_copy(
        update={
            "source": "fallback",
            "reasons": [*deterministic.reasons, f"llm_fallback:{reason}", *extra],
        }
    )


def compose_hybrid(deterministic: JevVerdict, llm: JevVerdict) -> JevVerdict:
    if deterministic.proposal_id != llm.proposal_id:
        raise ValueError("Jev verdicts refer to different proposals.")

    disagreement = abs(deterministic.probability - llm.probability)
    if disagreement > 0.3:
        return deterministic.model_copy(
            update={
                "source": "hybrid",
                "conflict": (
                    f"strong_disagreement:{deterministic.probability:.2f}/"
                    f"{llm.probability:.2f}"
                ),
                "reasons": [
                    *deterministic.reasons,
                    "llm_disagreement_preserved_deterministic",
                    *llm.reasons,
                ],
                "latency_ms": llm.latency_ms,
                "model": llm.model,
                "signals": {**deterministic.signals, **llm.signals},
            }
        )

    probability = _clamp(
        0.7 * deterministic.probability + 0.3 * llm.probability,
        0.0,
        1.0,
    )
    return JevVerdict(
        proposal_id=deterministic.proposal_id,
        source="hybrid",
        probability=probability,
        # A weighted combination has not been calibrated OOS. Preserve the
        # compatibility field but never present it as P(win).
        score_semantics="heuristic_decision_score",
        confidence=_clamp(
            0.7 * deterministic.confidence + 0.3 * llm.confidence,
            0.0,
            1.0,
        ),
        regime=llm.regime or deterministic.regime,
        conflict=llm.conflict,
        recommendation=recommendation_from_probability(probability),
        size_multiplier=size_multiplier_from_probability(probability),
        reasons=[*deterministic.reasons, *llm.reasons],
        latency_ms=llm.latency_ms,
        model=llm.model,
        signals={**deterministic.signals, **llm.signals},
    )


_RECOMMENDATION_LEVEL = {"reject": 0, "reduce": 1, "approve": 2}
_LEVEL_RECOMMENDATION = {0: "reject", 1: "reduce", 2: "approve"}
_LEVEL_SIZE = {0: 0.0, 1: 0.5, 2: 1.0}


def compose_with_analyst(
    hybrid: JevVerdict,
    analyst: AnalystVerdict,
) -> JevVerdict:
    """Merge advisory qualitative analysis into a Jev verdict.

    The analyst may only lower the action, never raise it. A ``reject`` from
    the analyst downgrades an ``approve`` to ``reduce`` rather than vetoing the
    trade outright; the Risk Gate remains the only hard veto. Any ``high``
    severity flag also caps the action at ``reduce``. Prices are never read
    from the analyst.
    """

    if hybrid.proposal_id != analyst.proposal_id:
        raise ValueError("Jev and analyst verdicts refer to different proposals.")

    base_level = _RECOMMENDATION_LEVEL[hybrid.recommendation]
    analyst_level = _RECOMMENDATION_LEVEL[analyst.recommendation]
    high_flags = [
        flag for flag in analyst.risk_flags if flag.severity == "high"
    ]
    if high_flags:
        analyst_level = min(analyst_level, 1)

    final_level = min(base_level, analyst_level)
    # An advisory reject cannot skip a level. It can stop a marginal trade,
    # but an otherwise approved trade is reduced rather than vetoed.
    if base_level == 2 and analyst_level == 0:
        final_level = 1

    final_recommendation = _LEVEL_RECOMMENDATION[final_level]
    final_size = min(_LEVEL_SIZE[final_level], float(hybrid.size_multiplier))
    if final_size <= 0.0:
        final_recommendation = "reject"
    elif final_size < 1.0 and final_recommendation == "approve":
        final_recommendation = "reduce"

    reasons = [
        *hybrid.reasons,
        f"analyst_model={analyst.model or 'unknown'}",
        f"analyst_recommendation={analyst.recommendation}",
        f"analyst_confidence={analyst.confidence:.2f}",
    ]
    if high_flags:
        reasons.append(
            "analyst_high_risk:"
            + ",".join(flag.code for flag in high_flags[:4])
        )
    if final_level < base_level:
        reasons.append(
            f"analyst_downgrade:{hybrid.recommendation}->{final_recommendation}"
        )
    else:
        reasons.append("analyst_no_downgrade")

    conflicts = [hybrid.conflict, analyst.conflict]
    if final_level < base_level:
        conflicts.append(
            f"analyst_downgrade:{hybrid.recommendation}->{final_recommendation}"
        )
    conflict = "; ".join(str(item) for item in conflicts if item) or None

    return hybrid.model_copy(
        update={
            "recommendation": final_recommendation,
            "size_multiplier": final_size,
            "conflict": conflict,
            "reasons": reasons,
            "analyst": analyst,
            "signals": {
                **hybrid.signals,
                "jev_recommendation": hybrid.recommendation,  # pre-analyst (arm B)
                "analyst_recommendation": analyst.recommendation,
                "analyst_confidence": analyst.confidence,
                "analyst_risk_flags": len(analyst.risk_flags),
                "analyst_high_risk_flags": len(high_flags),
            },
        }
    )


def jev_context_for_proposal(
    proposal: TradeProposal,
    *,
    config: EngineConfig,
    spread_bps: float | None,
    jev_store: Any = None,
    decision_now: datetime | None = None,
) -> JevContext:
    """Build a deterministic, price-free context for Jev.

    Agent features are already derived from the historical snapshot available at
    decision time.  This keeps the score useful without giving either Jev
    service executable prices or future information.

    When ``jev_store`` is provided, ``recent_expectancy`` is read from the
    PostgreSQL learning store: the average pnl_r of closed trades for this
    agent/symbol that closed strictly before ``decision_now`` (no future leak).
    If there are too few samples, ``recent_expectancy`` stays at 0.0 (neutral).
    """

    features = proposal.features
    structure = str(features.structure or "").lower()
    direction = str(proposal.direction).lower()
    expected_structure = "bullish" if direction == "long" else "bearish"
    regime_alignment = 1.0 if structure == expected_structure else (
        -1.0 if structure in {"bullish", "bearish"} else 0.0
    )
    session = str(features.session or "").lower()
    session_alignment = 1.0 if session in {"london", "ny", "new_york", "overlap"} else 0.5
    atr_pct = features.atr_pct
    if atr_pct is None or float(atr_pct) <= 0:
        volatility_fit = 0.5
    else:
        # Deliberately broad range until calibrated on real out-of-sample data.
        # ``atr_pct`` is a percentage (0.5 means 0.5%), not a decimal ratio.
        volatility_fit = max(0.0, min(1.0, 1.0 - abs(float(atr_pct) - 0.5) / 2.0))
    if spread_bps is None or config.max_spread_bps <= 0:
        spread_quality = 0.0
    else:
        spread_quality = max(0.0, min(1.0, 1.0 - float(spread_bps) / config.max_spread_bps))

    # ---- Learning from closed outcomes (no future leak) ----
    recent_expectancy = 0.0
    if jev_store is not None and decision_now is not None:
        try:
            expectancy = jev_store.recent_expectancy(
                agent=str(proposal.agent),
                symbol=str(proposal.symbol),
                before=decision_now,
            )
            if expectancy is not None:
                recent_expectancy = float(expectancy)
        except Exception:  # pragma: no cover - defensive
            recent_expectancy = 0.0

    return JevContext(
        regime_alignment=regime_alignment,
        session_alignment=session_alignment,
        volatility_fit=volatility_fit,
        spread_quality=spread_quality,
        recent_expectancy=recent_expectancy,
        regime=structure or None,
        atr_percentile=atr_pct,
    )


def evaluate_proposal(
    proposal: TradeProposal,
    context: JevContext | None = None,
    *,
    mode: str = "deterministic",
    llm_client: Any = None,
    analyst_client: Any = None,
) -> JevVerdict:
    deterministic = deterministic_verdict(proposal, context)
    normalized_mode = str(mode).strip().lower()
    if normalized_mode == "baseline":
        # Strategy-only control arm: the proposal still passes through the
        # orchestrator and Risk Gate, but no intelligence scorer can veto or
        # resize it.  This is intentionally distinct from ``deterministic``.
        return JevVerdict(
            proposal_id=proposal.proposal_id,
            source="deterministic",
            probability=1.0,
            score_semantics="heuristic_decision_score",
            confidence=1.0,
            recommendation="approve",
            size_multiplier=1.0,
            reasons=["ablation_baseline:no_intelligence_component"],
            latency_ms=0.0,
        )
    if normalized_mode == "deterministic":
        return deterministic
    if normalized_mode in {"analyst", "analyst_shadow"}:
        if analyst_client is None:
            return fallback_verdict(deterministic, "analyst_client_unavailable")
        try:
            analyst = analyst_client.evaluate(proposal, context, jev_verdict=deterministic)
        except Exception as exc:
            return fallback_verdict(deterministic, f"analyst_error:{type(exc).__name__}")
        if analyst is None:
            return fallback_verdict(deterministic, "analyst_unavailable")
        composed = compose_with_analyst(deterministic, analyst)
        if normalized_mode == "analyst_shadow":
            return deterministic.model_copy(
                update={
                    "reasons": [*deterministic.reasons, "analyst_shadow_observed"],
                    "analyst": analyst,
                }
            )
        return composed
    if normalized_mode not in {"llm", "hybrid", "hybrid_shadow"}:
        raise ValueError(f"Unsupported Jev mode {mode!r}.")
    if llm_client is None:
        return fallback_verdict(deterministic, "llm_client_unavailable")

    llm_verdict = llm_client.evaluate(proposal, context)
    if llm_verdict is None:  # keep the client's reason (e.g. below_min_quality) observable
        return fallback_verdict(deterministic, "llm_unavailable", getattr(llm_client, "last_error", None))
    if normalized_mode == "llm":
        # "llm" remains the Jev-only mode for backward compatibility. The
        # qualitative analyst participates only in hybrid mode.
        return llm_verdict

    composed = compose_hybrid(deterministic, llm_verdict)
    if analyst_client is None:
        return deterministic.model_copy(
            update={"reasons": [*deterministic.reasons, "jev_shadow_observed"]}
        ) if normalized_mode == "hybrid_shadow" else composed

    try:
        analyst = analyst_client.evaluate(
            proposal,
            context,
            jev_verdict=llm_verdict,
        )
    except Exception as exc:
        analyst = None
        analyst_error = f"{type(exc).__name__}:{exc}"
    else:
        analyst_error = getattr(analyst_client, "last_error", None) or "unavailable"

    if analyst is None:
        return composed.model_copy(
            update={
                "reasons": [
                    *composed.reasons,
                    f"analyst_fallback:{analyst_error}",
                ]
            }
        )
    combined = compose_with_analyst(composed, analyst)
    if normalized_mode == "hybrid_shadow":
        return deterministic.model_copy(
            update={
                "reasons": [*deterministic.reasons, "hybrid_shadow_observed"],
                "analyst": analyst,
            }
        )
    return combined


@dataclass(frozen=True)
class CalibrationRecord:
    agent: str
    source: str
    probability: float
    outcome: bool
    created_at: datetime = field(default_factory=utcnow_naive)


class CalibrationTracker:
    def __init__(self) -> None:
        self._records: list[CalibrationRecord] = []

    def reset(self) -> None:
        self._records.clear()

    def record(
        self,
        *,
        agent: str,
        source: str,
        probability: float,
        outcome: bool,
        created_at: datetime | None = None,
    ) -> CalibrationRecord:
        record = CalibrationRecord(
            agent=str(agent),
            source=str(source),
            probability=_clamp(probability, 0.0, 1.0),
            outcome=bool(outcome),
            created_at=created_at or utcnow_naive(),
        )
        self._records.append(record)
        return record

    def records(
        self,
        *,
        source: str | None = None,
        agent: str | None = None,
    ) -> list[CalibrationRecord]:
        selected = self._records
        if source is not None:
            selected = [record for record in selected if record.source == source]
        if agent is not None:
            selected = [record for record in selected if record.agent == agent]
        return list(selected)

    def brier_score(
        self,
        *,
        source: str | None = None,
        agent: str | None = None,
    ) -> float | None:
        selected = self.records(source=source, agent=agent)
        if not selected:
            return None
        total = 0.0
        for record in selected:
            actual = 1.0 if record.outcome else 0.0
            total += (record.probability - actual) ** 2
        return total / len(selected)

    def summary(self) -> dict[str, Any]:
        sources = sorted({record.source for record in self._records})
        agents = sorted({record.agent for record in self._records})
        return {
            "count": len(self._records),
            "brier_by_source": {
                source: self.brier_score(source=source) for source in sources
            },
            "brier_by_agent": {
                agent: self.brier_score(agent=agent) for agent in agents
            },
        }

    def llm_is_advisory_only(self, *, min_samples: int = 50) -> bool:
        deterministic = self.brier_score(source="deterministic")
        llm = self.brier_score(source="llm")
        deterministic_count = len(self.records(source="deterministic"))
        llm_count = len(self.records(source="llm"))
        if llm is None or deterministic is None:
            return True
        if llm_count < min_samples or deterministic_count < min_samples:
            return True
        return llm >= deterministic


def calibration_table(
    records: Iterable[CalibrationRecord],
    *,
    buckets: int = 10,
) -> dict[int, dict[str, float]]:
    if buckets <= 0:
        raise ValueError("Buckets must be positive.")
    table: dict[int, dict[str, float]] = {}
    for record in records:
        bucket = min(buckets - 1, int(record.probability * buckets))
        entry = table.setdefault(
            bucket,
            {"count": 0.0, "wins": 0.0, "sum_probability": 0.0},
        )
        entry["count"] += 1.0
        entry["wins"] += 1.0 if record.outcome else 0.0
        entry["sum_probability"] += record.probability

    for entry in table.values():
        count = entry["count"]
        entry["hit_rate"] = entry["wins"] / count if count else 0.0
        entry["average_probability"] = (
            entry["sum_probability"] / count if count else 0.0
        )
    return table
