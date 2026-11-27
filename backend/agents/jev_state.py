"""Jev (System One) state contract and question set jev-qs@1 (Wave 2.7).

JevState is a strict Pydantic model (`extra=forbid`) containing only
point-in-time, price-free data. Forbidden fields (absolute prices, account ID,
exact equity, tokens, orders, post-decision data) cause validation failure
*before* any network call.

The question set `jev-qs@1` defines typed Choice/Score/Noul answers with closed
domains. Distributions sum to 1 (±1e-6), no NaN.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

JevRegime = Literal["trend_up", "trend_down", "range", "compression", "chaotic", "unknown"]
JevSetupCoherence = Literal["invalid", "weak", "moderate", "strong"]
JevStrategyFit = Literal["compatible", "incompatible", "insufficient_evidence"]
JevTimeframeConflict = Literal["none", "low", "moderate", "high"]
JevAdvisoryAction = Literal["retain", "reduce", "abstain"]
JevNeedsReasoning = Literal["yes", "no", "uncertain"]


class JevState(BaseModel):
    """Point-in-time input to Jev. Strict: extra=forbid, no prices, no account data."""

    schema_version: str = Field(default="jev-state@1", min_length=1)
    snapshot_id: str = Field(..., min_length=1)
    proposal_id: str = Field(..., min_length=1)
    strategy_id: str = Field(..., min_length=1)
    strategy_version: str = Field(..., min_length=1)
    agent: str = Field(..., min_length=1)
    timeframe: str = Field(..., min_length=1)
    side: Literal["long", "short"]
    session: str = Field(..., min_length=1)
    structure: dict[str, Any] = Field(default_factory=dict)
    features_normalized_atr: dict[str, float] = Field(default_factory=dict)
    contradictions: list[str] = Field(default_factory=list)
    history_causal: list[dict[str, Any]] = Field(default_factory=list)
    available_at: datetime
    evidence_ids: list[str] = Field(default_factory=list)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _no_forbidden_fields(self) -> "JevState":
        """Reject any absolute prices, account IDs, equity, tokens or orders."""
        forbidden_prefixes = ("entry", "stop", "target", "price", "account", "equity", "token", "order")
        for field_name in self.model_fields_set:
            fl = field_name.lower()
            if any(fl.startswith(p) for p in forbidden_prefixes):
                raise ValueError(f"Forbidden field in JevState: {field_name}")
        # Check nested structures for absolute price-like keys.
        for key in list(self.structure.keys()) + list(self.features_normalized_atr.keys()):
            kl = key.lower()
            if any(p in kl for p in ("entry_price", "stop_loss", "take_profit", "account_id", "equity")):
                raise ValueError(f"Forbidden key in JevState nested data: {key}")
        return self


# ---------------------------------------------------------------------------
# Question set jev-qs@1
# ---------------------------------------------------------------------------


class JevQuestion(BaseModel):
    id: str
    type: Literal["Choice", "Score", "Noul"]
    domain: list[str] | None = None  # for Choice / Score
    min: float | None = None  # for Score
    max: float | None = None  # for Score


JEV_QS_1: dict[str, JevQuestion] = {
    "regime": JevQuestion(
        id="regime",
        type="Choice",
        domain=[
            "trend_up", "trend_down", "range", "compression", "chaotic", "unknown",
        ],
    ),
    "setup_coherence": JevQuestion(
        id="setup_coherence",
        type="Score",
        domain=["invalid", "weak", "moderate", "strong"],
    ),
    "strategy_fit": JevQuestion(
        id="strategy_fit",
        type="Choice",
        domain=["compatible", "incompatible", "insufficient_evidence"],
    ),
    "timeframe_conflict": JevQuestion(
        id="timeframe_conflict",
        type="Score",
        domain=["none", "low", "moderate", "high"],
    ),
    "evidence_sufficient": JevQuestion(
        id="evidence_sufficient",
        type="Noul",
    ),
    "advisory_action": JevQuestion(
        id="advisory_action",
        type="Choice",
        domain=["retain", "reduce", "abstain"],
    ),
    "needs_reasoning": JevQuestion(
        id="needs_reasoning",
        type="Choice",
        domain=["yes", "no", "uncertain"],
    ),
}


def validate_jev_answers(answers: dict[str, Any]) -> tuple[bool, str | None]:
    """Validate Jev answers against jev-qs@1 domains.

    Returns (ok, rejection_code).
    """
    for qid, question in JEV_QS_1.items():
        if qid not in answers:
            continue
        value = answers[qid]
        if question.type == "Choice":
            if value not in (question.domain or []):
                return False, "OUT_OF_DOMAIN"
        elif question.type == "Score":
            if not isinstance(value, (int, float)):
                return False, "INVALID_SCORE"
            if value < 0 or value > 1:
                return False, "INVALID_SCORE_RANGE"
        elif question.type == "Noul":
            if value not in (True, False, None):
                return False, "INVALID_NOUL"
    # Distribution check: categorical probabilities must sum to 1 (±1e-6), no NaN.
    import math

    for qid, value in answers.items():
        if isinstance(value, dict):
            total = sum(float(v) for v in value.values() if isinstance(v, (int, float)))
            if not math.isclose(total, 1.0, abs_tol=1e-6):
                return False, "INVALID_DISTRIBUTION"
            if any(math.isnan(float(v)) for v in value.values() if isinstance(v, (int, float))):
                return False, "INVALID_DISTRIBUTION"
    return True, None


__all__ = [
    "JevState",
    "JevQuestion",
    "JEV_QS_1",
    "validate_jev_answers",
    "JevRegime",
    "JevSetupCoherence",
    "JevStrategyFit",
    "JevTimeframeConflict",
    "JevAdvisoryAction",
    "JevNeedsReasoning",
]
