"""trade-analyst-v2 schema and analyst-prompt@2 (Wave 2.8).

Price-free advisory output from the analyst model. `extra=forbid`. Rejects:
* PRICE_IN_RESPONSE — any price key or price-formatted number in free text
* UNKNOWN_EVIDENCE_ID — cited evidence_id not in the snapshot
* ID_MISMATCH — proposal_id/snapshot_id mismatch
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

AnalystRecommendation = Literal["RETAIN", "REDUCE", "ABSTAIN", "REJECT_ADVISORY"]
AnalystRegime = Literal["TREND_UP", "TREND_DOWN", "RANGE", "COMPRESSION", "CHAOTIC", "UNKNOWN"]
AnalystConflict = Literal["NONE", "LOW", "MODERATE", "HIGH"]
AnalystUncertainty = Literal["LOW", "MODERATE", "HIGH"]
AnalystRiskSeverity = Literal["LOW", "MEDIUM", "HIGH"]


class AnalystRiskFlag(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    severity: AnalystRiskSeverity = "LOW"
    detail: str = Field(default="", max_length=280)


class TradeAnalystV2(BaseModel):
    """Structured, price-free analyst output. Advisory only."""

    schema_version: str = Field(default="2", min_length=1)
    snapshot_id: str = Field(..., min_length=1)
    proposal_id: str = Field(..., min_length=1)
    recommendation: AnalystRecommendation
    regime: AnalystRegime
    conflict: AnalystConflict
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradictory_evidence_ids: list[str] = Field(default_factory=list)
    risk_flags: list[AnalystRiskFlag] = Field(default_factory=list)
    uncertainty: AnalystUncertainty
    summary: str = Field(default="", max_length=400)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _validate_ids_and_prices(self) -> "TradeAnalystV2":
        # Reject price-like content in summary.
        import re

        # Price-like: any decimal number (1.08345, 4051.2) or an integer with
        # 4+ digits (4051, 4,051). Small integers ("2 confirmations") are allowed.
        price_pat = re.compile(r"\b\d+[.,]\d+\b|\b\d{4,}\b")
        if price_pat.search(self.summary):
            raise ValueError("PRICE_IN_RESPONSE")
        # No price keys at top level (extra=forbid already blocks unknown keys,
        # but be explicit about known forbidden names).
        forbidden = {"entry", "stop_loss", "take_profit", "price", "level"}
        for key in forbidden:
            if key in self.model_fields_set:
                raise ValueError("PRICE_IN_RESPONSE")
        return self


_PRICE_KEYS = {"entry", "stop_loss", "stop", "take_profit", "target", "price", "level", "sl", "tp"}


def _contains_price_key(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            str(k).strip().lower() in _PRICE_KEYS or _contains_price_key(v)
            for k, v in value.items()
        )
    if isinstance(value, list):
        return any(_contains_price_key(v) for v in value)
    return False


def validate_analyst_response(
    response: dict[str, Any],
    snapshot_id: str,
    proposal_id: str,
    known_evidence_ids: set[str],
) -> tuple[bool, str | None]:
    """Validate an analyst response dict.

    Returns (ok, rejection_code).
    """
    # Price keys anywhere in the payload are a price hallucination, not just an
    # unknown field: report them as PRICE_IN_RESPONSE before schema parsing.
    if _contains_price_key(response):
        return False, "PRICE_IN_RESPONSE"
    try:
        verdict = TradeAnalystV2(**response)
    except ValueError as exc:
        msg = str(exc)
        if "PRICE_IN_RESPONSE" in msg:
            return False, "PRICE_IN_RESPONSE"
        return False, "INVALID_SCHEMA"

    if verdict.snapshot_id != snapshot_id:
        return False, "ID_MISMATCH"
    if verdict.proposal_id != proposal_id:
        return False, "ID_MISMATCH"

    cited = set(verdict.supporting_evidence_ids) | set(verdict.contradictory_evidence_ids)
    unknown = cited - known_evidence_ids
    if unknown:
        return False, "UNKNOWN_EVIDENCE_ID"

    return True, None


__all__ = [
    "TradeAnalystV2",
    "AnalystRiskFlag",
    "validate_analyst_response",
    "AnalystRecommendation",
    "AnalystRegime",
    "AnalystConflict",
    "AnalystUncertainty",
]
