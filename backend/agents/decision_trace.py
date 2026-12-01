"""Per-proposal decision trace for the replay pipeline.

One trace per (non-duplicate) proposal answers *where* it died: setup gate,
Jev, DeepSeek, veto policy, orchestrator caps or the Risk Gate.  Traces are
plain dicts so they serialise straight into the backtest payload; the research
layer adds counterfactual outcomes later (``backend.research.model_arms``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from backend.domain.agent_models import JevVerdict, OrchestratorDecision, TradeProposal

JEV_SIGNAL_KEYS = (
    "approve_probability",
    "reduce_probability",
    "reject_probability",
    "accept_probability",
    "choice_confidence",
    "quality_probability",
    "direction_supported",
    "regime_fit",
    "execution_fit",
    "risk_reward_ok",
    "state_sufficient",
    "veto_class",
)


def _jev_section(verdict: JevVerdict | None) -> dict[str, Any] | None:
    if verdict is None:
        return None
    signals = verdict.signals or {}
    fallback = [reason for reason in verdict.reasons if "fallback" in reason]
    return {
        "source": verdict.source,
        "model": verdict.model,
        "recommendation": verdict.recommendation,
        # Recommendation before the DeepSeek composition (arm B).
        "jev_recommendation": signals.get("jev_recommendation", verdict.recommendation),
        "probability": verdict.probability,
        "confidence": verdict.confidence,
        "size_multiplier": verdict.size_multiplier,
        "conflict": verdict.conflict,
        "fallback": fallback,
        "signals": {key: signals[key] for key in JEV_SIGNAL_KEYS if key in signals},
        "policy_reasons": [r for r in verdict.reasons if r.startswith(("veto_policy", "divergence"))],
    }


def _analyst_section(verdict: JevVerdict | None) -> dict[str, Any] | None:
    analyst = verdict.analyst if verdict is not None else None
    if analyst is None:
        return None
    return {
        "model": analyst.model,
        "recommendation": analyst.recommendation,
        "confidence": analyst.confidence,
        "regime": analyst.regime,
        "risk_flags": [f"{flag.code}:{flag.severity}" for flag in analyst.risk_flags],
        "summary": analyst.summary,
    }


def build_trace(proposal: TradeProposal, verdict: JevVerdict | None, now: datetime) -> dict[str, Any]:
    context = proposal.context or {}
    return {
        "proposal_id": proposal.proposal_id,
        "time": now.isoformat(),
        "bar_timestamp": proposal.bar_timestamp.isoformat() if proposal.bar_timestamp else None,
        "symbol": proposal.symbol,
        "agent": proposal.agent,
        "setup": context.get("pattern_origin"),
        "pattern_type": context.get("pattern_type"),
        "direction": proposal.direction,
        "entry": proposal.entry,
        "stop_loss": proposal.stop_loss,
        "take_profit": proposal.take_profit,
        "rr": proposal.rr,
        "quality_score": proposal.quality_score,
        "confidence": proposal.confidence,
        "quality_gate": context.get("quality_gate"),
        "setup_score": context.get("setup_score"),
        "jev": _jev_section(verdict),
        "analyst": _analyst_section(verdict),
        "stage": "pending",
        "reasons": [],
    }


def record_cycle(
    traces: list[dict[str, Any]],
    proposals: Iterable[TradeProposal],
    verdicts: Iterable[JevVerdict],
    decision: OrchestratorDecision,
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """Append one trace per proposal and stamp the orchestrator outcome."""

    verdict_by_id = {verdict.proposal_id: verdict for verdict in verdicts}
    rejected = {str(item.get("proposal_id")): item for item in decision.rejected}
    cycle: dict[str, dict[str, Any]] = {}
    for proposal in proposals:
        trace = build_trace(proposal, verdict_by_id.get(proposal.proposal_id), now)
        if proposal.proposal_id in rejected:
            trace["stage"] = "orchestrator_rejected"
            trace["reasons"] = list(rejected[proposal.proposal_id].get("reasons", []))
        elif decision.selected is not None and decision.selected.proposal_id == proposal.proposal_id:
            trace["stage"] = "selected"
        traces.append(trace)
        cycle[proposal.proposal_id] = trace
    return cycle


def mark(
    cycle: dict[str, dict[str, Any]],
    proposal_id: str,
    stage: str,
    reasons: Iterable[str] = (),
) -> None:
    trace = cycle.get(proposal_id)
    if trace is not None:
        trace["stage"] = stage
        trace["reasons"] = [*trace["reasons"], *reasons]


def stage_counts(traces: Iterable[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for trace in traces:
        counts[trace["stage"]] = counts.get(trace["stage"], 0) + 1
    return counts


__all__ = ["build_trace", "mark", "record_cycle", "stage_counts"]
