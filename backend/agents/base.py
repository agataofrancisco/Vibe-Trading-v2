from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

import pandas as pd

from backend.agents.snapshot import MarketSnapshot
from backend.domain.agent_models import AgentFeatures, TradeProposal
from backend.domain.models import EngineConfig, utcnow_naive

VALID_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"}


class ProposalValidationError(ValueError):
    """Raised when an agent proposal violates the shared contract."""


@dataclass(frozen=True)
class AgentContext:
    symbol: str
    snapshot: MarketSnapshot
    config: EngineConfig
    spread_bps: float | None = None
    now: datetime = field(default_factory=utcnow_naive)

    def frame(self, timeframe: str) -> pd.DataFrame | None:
        return self.snapshot.frame(timeframe)


def last_bar_time(frame: pd.DataFrame) -> datetime | None:
    if isinstance(frame.index, pd.DatetimeIndex) and len(frame) > 0:
        return frame.index[-1].to_pydatetime()
    return None


def session_from_frame(frame: pd.DataFrame) -> str | None:
    from backend.agents.features import session_of

    return session_of(last_bar_time(frame))


def make_proposal_id(
    *,
    agent: str,
    symbol: str,
    timeframe: str,
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    bar_timestamp: datetime | None,
) -> str:
    payload = "|".join(
        [
            str(agent).strip().lower(),
            str(symbol).strip().upper(),
            str(timeframe).strip().upper(),
            str(direction).strip().lower(),
            f"{float(entry):.8f}",
            f"{float(stop_loss):.8f}",
            f"{float(take_profit):.8f}",
            bar_timestamp.isoformat() if bar_timestamp is not None else "",
        ]
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"prop_{digest}"


def build_proposal(
    *,
    agent: str,
    symbol: str,
    timeframe: str,
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    confidence: float,
    quality_score: float,
    features: AgentFeatures,
    reasons: Iterable[str] = (),
    session: str | None = None,
    bar_timestamp: datetime | None = None,
    snapshot_id: str | None = None,
    strategy_id: str | None = None,
    strategy_version: str | None = None,
    context: dict[str, Any] | None = None,
) -> TradeProposal:
    risk = abs(float(entry) - float(stop_loss))
    reward = abs(float(take_profit) - float(entry))
    if risk <= 0:
        raise ProposalValidationError("Stop loss must differ from entry.")
    if reward <= 0:
        raise ProposalValidationError("Take profit must differ from entry.")

    normalized_direction = str(direction).strip().lower()
    if normalized_direction not in {"long", "short"}:
        raise ProposalValidationError("Direction must be long or short.")

    rr = reward / risk
    proposal_id = make_proposal_id(
        agent=agent,
        symbol=symbol,
        timeframe=timeframe,
        direction=normalized_direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        bar_timestamp=bar_timestamp,
    )
    return TradeProposal(
        proposal_id=proposal_id,
        agent=agent,
        symbol=str(symbol).strip().upper(),
        timeframe=str(timeframe).strip().upper(),
        direction=normalized_direction,
        entry=float(entry),
        stop_loss=float(stop_loss),
        take_profit=float(take_profit),
        rr=rr,
        confidence=max(0.0, min(1.0, float(confidence))),
        quality_score=max(0.0, min(100.0, float(quality_score))),
        features=features,
        session=session,
        bar_timestamp=bar_timestamp,
        snapshot_id=snapshot_id,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        reasons=list(reasons),
        context=dict(context or {}),
    )


def validate_proposal(
    proposal: TradeProposal,
    *,
    expected_agent: str | None = None,
    min_rr: float = 1.0,
) -> None:
    if expected_agent is not None and proposal.agent != expected_agent:
        raise ProposalValidationError(
            f"Proposal agent {proposal.agent!r} does not match {expected_agent!r}."
        )
    if proposal.timeframe not in VALID_TIMEFRAMES:
        raise ProposalValidationError(f"Invalid proposal timeframe {proposal.timeframe!r}.")

    risk = abs(proposal.entry - proposal.stop_loss)
    reward = abs(proposal.take_profit - proposal.entry)
    if risk <= 0 or reward <= 0:
        raise ProposalValidationError("Proposal risk and reward must be positive.")

    computed_rr = reward / risk
    tolerance = max(0.05, proposal.rr * 0.05)
    if abs(computed_rr - proposal.rr) > tolerance:
        raise ProposalValidationError(
            f"Proposal rr {proposal.rr:.4f} does not match levels ({computed_rr:.4f})."
        )
    if proposal.rr < min_rr - 1e-9:
        raise ProposalValidationError(
            f"Proposal rr {proposal.rr:.4f} is below the minimum {min_rr:.2f}."
        )

    if proposal.direction == "long":
        if not (proposal.stop_loss < proposal.entry < proposal.take_profit):
            raise ProposalValidationError("Long proposal has invalid protective levels.")
    else:
        if not (proposal.take_profit < proposal.entry < proposal.stop_loss):
            raise ProposalValidationError("Short proposal has invalid protective levels.")


class BaseAgent(ABC):
    key: str = ""
    timeframes: tuple[str, ...] = ()
    default_min_quality: float = 0.0
    default_min_confidence: float = 0.0
    min_rr: float = 1.0
    cooldown_sec: float = 0.0

    def __init__(self) -> None:
        self._last_emitted: dict[str, datetime] = {}

    def reset(self) -> None:
        self._last_emitted.clear()

    def _cooldown_active(self, context: AgentContext) -> bool:
        if self.cooldown_sec <= 0:
            return False
        last = self._last_emitted.get(context.symbol.upper())
        if last is None:
            return False
        return (context.now - last).total_seconds() < self.cooldown_sec

    def _thresholds(self, context: AgentContext) -> tuple[float, float]:
        quality = context.config.agent_min_quality.get(
            self.key,
            self.default_min_quality,
        )
        confidence = context.config.agent_min_confidence.get(
            self.key,
            self.default_min_confidence,
        )
        return float(quality), float(confidence)

    def propose(self, context: AgentContext) -> TradeProposal | None:
        if not context.config.agent_enabled.get(self.key, True):
            return None
        if self._cooldown_active(context):
            return None

        proposal = self.analyze(context)
        if proposal is None:
            return None

        if proposal.strategy_id is None:
            raise ProposalValidationError("PLAYBOOK_CONTRACT_MISSING: proposal has no strategy_id")
        from backend.strategies.playbooks import require_registered_playbook

        try:
            require_registered_playbook(proposal.strategy_id, proposal.strategy_version)
        except KeyError as exc:
            raise ProposalValidationError(str(exc)) from exc

        validate_proposal(proposal, expected_agent=self.key, min_rr=self.min_rr)
        # Single quality gate: a setup-scored proposal is judged only by its
        # own setup gate; generic agent thresholds apply to everything else.
        gate = proposal.context.get("quality_gate")
        if isinstance(gate, dict) and gate.get("source") == "setup":
            min_quality = float(gate["min_quality"])
            min_confidence = float(gate["min_confidence"])
        else:
            min_quality, min_confidence = self._thresholds(context)
            proposal.context["quality_gate"] = {
                "source": "agent_config",
                "min_quality": min_quality,
                "min_confidence": min_confidence,
                "passed": True,
            }
        if proposal.quality_score < min_quality:
            return None
        if proposal.confidence < min_confidence:
            return None

        self._last_emitted[context.symbol.upper()] = context.now
        return proposal

    @abstractmethod
    def analyze(self, context: AgentContext) -> TradeProposal | None:
        """Return a fully specified proposal or None for no-trade."""
