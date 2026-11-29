from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from backend.domain.models import utcnow_naive


AgentKey = Literal["scalper", "day_trader", "swing"]
JevSource = Literal["deterministic", "llm", "hybrid", "fallback"]
AnalystSource = Literal["deepseek", "fallback"]
AnalystRegime = Literal["trending", "ranging", "volatile", "quiet", "unclear"]
ProposalStatus = Literal["proposed", "selected", "rejected", "executed", "closed", "failed"]


class AgentFeatures(BaseModel):
    """Deterministic feature snapshot computed from bars and quotes.

    Causal fields (``event_time``, ``available_at``,
    ``definition_version``) make each feature point-in-time: a feature is only
    usable when its ``available_at`` is at or before the decision time, and
    ``event_time`` records when the underlying bar closed. This prevents
    look-ahead leakage in replays and live decisions.
    """

    atr: Optional[float] = None
    atr_pct: Optional[float] = None
    ema_fast: Optional[float] = None
    ema_slow: Optional[float] = None
    ema_trend: Optional[float] = None
    body_ratio: Optional[float] = None
    upper_wick_ratio: Optional[float] = None
    lower_wick_ratio: Optional[float] = None
    relative_volume: Optional[float] = None
    spread_bps: Optional[float] = None
    structure: Optional[str] = None
    bos_choch: Optional[str] = None
    fvg: Optional[str] = None
    order_block: Optional[str] = None
    premium_discount: Optional[str] = None
    liquidity_sweep: Optional[str] = None
    power_of_three: Optional[str] = None
    displacement_atr: Optional[float] = None
    session: Optional[str] = None
    event_time: Optional[datetime] = None
    available_at: Optional[datetime] = None
    definition_version: Optional[str] = None
    extra: Dict[str, Any] = Field(default_factory=dict)


class TradeProposal(BaseModel):
    """A trading proposal emitted by an agent.

    ``snapshot_id`` references the immutable ``CausalSnapshot``/``MarketSnapshot``
    from which this proposal was computed, enabling full auditability and
    point-in-time replay of exactly which market view drove each decision.
    """

    proposal_id: str = Field(..., min_length=1)
    agent: AgentKey
    symbol: str = Field(..., min_length=1)
    timeframe: str = Field(..., min_length=1)
    direction: Literal["long", "short"]
    entry: float = Field(..., gt=0)
    stop_loss: float = Field(..., gt=0)
    take_profit: float = Field(..., gt=0)
    rr: float = Field(..., gt=0)
    confidence: float = Field(ge=0.0, le=1.0)
    quality_score: float = Field(ge=0.0, le=100.0)
    features: AgentFeatures = Field(default_factory=AgentFeatures)
    session: Optional[str] = None
    bar_timestamp: Optional[datetime] = None
    snapshot_id: Optional[str] = None
    strategy_id: Optional[str] = None
    strategy_version: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow_naive)
    reasons: List[str] = Field(default_factory=list)
    context: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_protective_levels(self):
        if self.direction == "long":
            if not (self.stop_loss < self.entry < self.take_profit):
                raise ValueError("Long proposal requires stop_loss < entry < take_profit.")
        else:
            if not (self.take_profit < self.entry < self.stop_loss):
                raise ValueError("Short proposal requires take_profit < entry < stop_loss.")
        return self


class AnalystRiskFlag(BaseModel):
    """A qualitative risk observation returned by the advisory analyst."""

    code: str = Field(..., min_length=1, max_length=64)
    severity: Literal["low", "medium", "high"] = "low"
    detail: str = Field(default="", max_length=280)


class AnalystVerdict(BaseModel):
    """Structured, price-free output from the qualitative analyst model.

    This is deliberately separate from ``JevVerdict``: Jev returns typed
    probabilistic judgments, while the analyst returns narrative context and
    risk flags. Code composes both and owns the final action.
    """

    proposal_id: str = Field(..., min_length=1)
    source: AnalystSource = "deepseek"
    model: Optional[str] = None
    summary: str = Field(default="", max_length=600)
    regime: Optional[AnalystRegime] = None
    conflict: Optional[str] = Field(default=None, max_length=280)
    risk_flags: List[AnalystRiskFlag] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    recommendation: Literal["approve", "reduce", "reject"] = "approve"
    reasons: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    latency_ms: Optional[float] = None
    usage: Dict[str, Any] = Field(default_factory=dict)
    advisory_only: bool = True


class JevVerdict(BaseModel):
    proposal_id: str = Field(..., min_length=1)
    source: JevSource = "deterministic"
    # Compatibility wire field.  For deterministic verdicts it is a bounded
    # *decision score*, not an estimated P(win); calibration is required
    # before any consumer may interpret it as a probability.
    probability: float = Field(ge=0.0, le=1.0)
    score_semantics: Literal[
        "heuristic_decision_score", "calibrated_probability", "provider_probability"
    ] = "heuristic_decision_score"
    confidence: float = Field(ge=0.0, le=1.0)
    regime: Optional[str] = None
    conflict: Optional[str] = None
    recommendation: Literal["approve", "reduce", "reject"] = "approve"
    size_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    reasons: List[str] = Field(default_factory=list)
    latency_ms: Optional[float] = None
    model: Optional[str] = None
    # Typed Jev answers and usage. Kept separate from free-form reasons so the
    # raw judgments remain observable and can be recalibrated later.
    signals: Dict[str, Any] = Field(default_factory=dict)
    # Optional qualitative analysis. Advisory only: code composes it and may
    # only use it to downgrade, never to set prices or bypass the Risk Gate.
    analyst: Optional[AnalystVerdict] = None

    @property
    def decision_score(self) -> float:
        """Explicit name for the compatibility `probability` transport value."""

        return self.probability

    @property
    def is_calibrated_probability(self) -> bool:
        return self.score_semantics == "calibrated_probability"


class OrchestratorDecision(BaseModel):
    decision_id: str = Field(..., min_length=1)
    symbol: str = Field(..., min_length=1)
    selected: Optional[TradeProposal] = None
    rejected: List[Dict[str, Any]] = Field(default_factory=list)
    conflict: Optional[str] = None
    priority: Optional[str] = None
    reasons: List[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow_naive)


class GlobalRiskDecision(BaseModel):
    approved: bool
    size_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    kill_switch_triggered: bool = False
    reasons: List[str] = Field(default_factory=list)
    details: Dict[str, Any] = Field(default_factory=dict)


class AgentCycleResult(BaseModel):
    symbol: str = Field(..., min_length=1)
    proposals: List[TradeProposal] = Field(default_factory=list)
    verdicts: List[JevVerdict] = Field(default_factory=list)
    decision: Optional[OrchestratorDecision] = None
    risk: Optional[GlobalRiskDecision] = None
    analysis: Optional[Any] = None
    action_taken: bool = False
    summary: str = ""
