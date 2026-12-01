from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

from backend.domain.agent_models import JevVerdict, OrchestratorDecision, TradeProposal
from backend.domain.models import EngineConfig

TIMEFRAME_RANK: dict[str, int] = {
    "W1": 6,
    "D1": 5,
    "H4": 4,
    "H1": 3,
    "M15": 2,
    "M5": 1,
    "M1": 0,
}
AGENT_RANK: dict[str, int] = {"swing": 3, "day_trader": 2, "scalper": 1}
# veto_class (set by backend.agents.veto_policy) -> orchestrator rejection reason.
VETO_REASONS: dict[str, str] = {
    "reject": "jev_rejected",
    "abstain": "jev_abstained",
    "manual_review": "manual_review_divergence",
}


@dataclass(frozen=True)
class OpenPosition:
    symbol: str
    direction: str
    timeframe: str
    agent: str


@dataclass
class AgentUsage:
    trades_today: dict[str, int] = field(default_factory=dict)
    open_positions: dict[str, int] = field(default_factory=dict)


@dataclass
class OrchestratorContext:
    symbol: str
    config: EngineConfig
    open_position: OpenPosition | None = None
    usage: AgentUsage = field(default_factory=AgentUsage)
    manual_override_proposal_id: str | None = None
    # When the Jev learning store has too few closed outcomes for an agent/symbol
    # (cold start), use this lower probability threshold instead of
    # config.jev_min_probability so the pipeline can generate trades and fill
    # the learning history.
    jev_min_probability_override: float | None = None


def _rank_timeframe(timeframe: str) -> int:
    return TIMEFRAME_RANK.get(str(timeframe).strip().upper(), -1)


def _rank_agent(agent: str) -> int:
    return AGENT_RANK.get(str(agent).strip().lower(), 0)


def _rejection(
    proposal: TradeProposal,
    reasons: Iterable[str],
    verdict: JevVerdict | None = None,
) -> dict[str, Any]:
    return {
        "proposal_id": proposal.proposal_id,
        "agent": proposal.agent,
        "timeframe": proposal.timeframe,
        "direction": proposal.direction,
        "quality_score": proposal.quality_score,
        "confidence": proposal.confidence,
        "jev_probability": verdict.probability if verdict is not None else None,
        "reasons": list(reasons),
    }


def _eligibility_reasons(
    proposal: TradeProposal,
    verdict: JevVerdict | None,
    context: OrchestratorContext,
) -> list[str]:
    config = context.config
    agent = str(proposal.agent).strip().lower()
    reasons: list[str] = []

    if str(proposal.symbol).strip().upper() != str(context.symbol).strip().upper():
        reasons.append("symbol_mismatch")
    if not config.agent_enabled.get(agent, False):
        reasons.append("agent_disabled")
    # Single quality gate: the setup gate already judged setup-scored proposals.
    if not proposal.context.get("setup_gate_passed"):
        if proposal.quality_score < config.agent_min_quality.get(agent, 0.0):
            reasons.append("below_agent_quality")
        if proposal.confidence < config.agent_min_confidence.get(agent, 0.0):
            reasons.append("below_agent_confidence")
    if verdict is None:
        reasons.append("missing_jev_verdict")
    else:
        veto_class = verdict.signals.get("veto_class")
        if verdict.proposal_id != proposal.proposal_id:
            reasons.append("jev_proposal_mismatch")
        if veto_class in VETO_REASONS:
            reasons.append(VETO_REASONS[veto_class])
        elif verdict.recommendation == "reject":
            reasons.append("jev_rejected")
        jev_threshold = (
            context.jev_min_probability_override
            if context.jev_min_probability_override is not None
            else config.jev_min_probability
        )
        # A veto the policy refused (low-confidence reject) must not come back
        # through the probability threshold.
        if verdict.probability < jev_threshold and veto_class != "override_low_confidence":
            reasons.append("below_jev_probability")

    daily_cap = config.agent_max_trades_per_day.get(agent, 0)
    if context.usage.trades_today.get(agent, 0) >= daily_cap:
        reasons.append("daily_trade_cap")
    concurrent_cap = config.agent_max_concurrent.get(agent, 0)
    if context.usage.open_positions.get(agent, 0) >= concurrent_cap:
        reasons.append("agent_concurrent_cap")

    return reasons


def _open_position_block_reason(
    winner: TradeProposal,
    verdict: JevVerdict,
    open_position: OpenPosition,
) -> str | None:
    open_agent = str(open_position.agent).strip().lower()
    open_direction = str(open_position.direction).strip().lower()
    winner_direction = str(winner.direction).strip().lower()

    if (
        winner.agent == "scalper"
        and open_agent in {"day_trader", "swing"}
        and open_direction != winner_direction
    ):
        return "scalper_blocked_by_higher_timeframe_position"

    winner_rank = _rank_timeframe(winner.timeframe)
    open_rank = _rank_timeframe(open_position.timeframe)
    if open_direction == winner_direction:
        if winner_rank < open_rank:
            return "lower_timeframe_same_direction"
        return None

    if winner_rank <= open_rank:
        return "opposite_position_not_higher_timeframe"
    if winner.quality_score < 75.0 or verdict.probability < 0.70:
        return "opposite_position_not_strong_enough"
    return None


def _non_winner_reason(
    candidate: TradeProposal,
    winner: TradeProposal,
) -> list[str]:
    if (
        candidate.direction != winner.direction
        and _rank_timeframe(candidate.timeframe) < _rank_timeframe(winner.timeframe)
    ):
        return ["conflict_with_higher_timeframe"]
    if candidate.direction == winner.direction:
        return ["lower_priority_same_direction"]
    return ["lower_priority"]


def make_decision_id(
    *,
    symbol: str,
    selected: TradeProposal | None,
    rejected: Iterable[dict[str, Any]],
    open_position: OpenPosition | None,
    override: str | None,
) -> str:
    payload = {
        "symbol": str(symbol).strip().upper(),
        "selected": selected.proposal_id if selected is not None else None,
        "rejected": sorted(
            str(item.get("proposal_id")) for item in rejected
        ),
        "open_position": (
            None
            if open_position is None
            else {
                "direction": open_position.direction,
                "timeframe": open_position.timeframe,
                "agent": open_position.agent,
            }
        ),
        "override": override,
    }
    serialized = json.dumps(payload, sort_keys=True, default=str)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:24]
    return f"dec_{digest}"


def select_proposal(
    proposals: Iterable[TradeProposal],
    verdicts: Iterable[JevVerdict],
    context: OrchestratorContext,
) -> OrchestratorDecision:
    verdict_by_id: dict[str, JevVerdict] = {}
    for verdict in verdicts:
        verdict_by_id.setdefault(verdict.proposal_id, verdict)

    eligible: list[tuple[TradeProposal, JevVerdict]] = []
    rejected: list[dict[str, Any]] = []

    for proposal in proposals:
        verdict = verdict_by_id.get(proposal.proposal_id)
        reasons = _eligibility_reasons(proposal, verdict, context)
        if reasons:
            rejected.append(_rejection(proposal, reasons, verdict))
        else:
            assert verdict is not None
            eligible.append((proposal, verdict))

    if not eligible:
        decision_id = make_decision_id(
            symbol=context.symbol,
            selected=None,
            rejected=rejected,
            open_position=context.open_position,
            override=context.manual_override_proposal_id,
        )
        return OrchestratorDecision(
            decision_id=decision_id,
            symbol=str(context.symbol).strip().upper(),
            selected=None,
            rejected=rejected,
            reasons=["no_eligible_proposals"],
        )

    eligible.sort(
        key=lambda item: (
            _rank_timeframe(item[0].timeframe),
            _rank_agent(item[0].agent),
            item[0].quality_score,
            item[0].confidence,
            item[1].probability,
        ),
        reverse=True,
    )

    winner, winner_verdict = eligible[0]
    decision_reasons = [
        f"eligible={len(eligible)}",
        f"priority={winner.agent}:{winner.timeframe}",
    ]
    manual_override = False

    if context.manual_override_proposal_id:
        for proposal, verdict in eligible:
            if proposal.proposal_id == context.manual_override_proposal_id:
                winner, winner_verdict = proposal, verdict
                manual_override = True
                decision_reasons[1] = f"priority={winner.agent}:{winner.timeframe}"
                decision_reasons.append("manual_override")
                break

    if context.open_position is not None and not manual_override:
        block_reason = _open_position_block_reason(
            winner,
            winner_verdict,
            context.open_position,
        )
        if block_reason is not None:
            rejected.append(_rejection(winner, [block_reason], winner_verdict))
            for proposal, verdict in eligible:
                if proposal.proposal_id == winner.proposal_id:
                    continue
                rejected.append(
                    _rejection(
                        proposal,
                        ["winner_blocked_by_open_position"],
                        verdict,
                    )
                )
            decision_id = make_decision_id(
                symbol=context.symbol,
                selected=None,
                rejected=rejected,
                open_position=context.open_position,
                override=context.manual_override_proposal_id,
            )
            return OrchestratorDecision(
                decision_id=decision_id,
                symbol=str(context.symbol).strip().upper(),
                selected=None,
                rejected=rejected,
                conflict=block_reason,
                priority=None,
                reasons=[*decision_reasons, f"blocked={block_reason}"],
            )

    for proposal, verdict in eligible:
        if proposal.proposal_id == winner.proposal_id:
            continue
        rejected.append(
            _rejection(
                proposal,
                _non_winner_reason(proposal, winner),
                verdict,
            )
        )

    decision_id = make_decision_id(
        symbol=context.symbol,
        selected=winner,
        rejected=rejected,
        open_position=context.open_position,
        override=context.manual_override_proposal_id,
    )
    return OrchestratorDecision(
        decision_id=decision_id,
        symbol=str(context.symbol).strip().upper(),
        selected=winner,
        rejected=rejected,
        priority=f"{winner.agent}:{winner.timeframe}",
        reasons=decision_reasons,
    )
