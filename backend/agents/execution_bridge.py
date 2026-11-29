from __future__ import annotations

from typing import Any

from backend.domain.agent_models import (
    GlobalRiskDecision,
    JevVerdict,
    OrchestratorDecision,
    TradeProposal,
)
from backend.domain.models import EngineConfig, StrategyAnalysis, WatchlistItem

MULTI_AGENT_TIMEFRAME = "MULTI"
MULTI_AGENT_STRATEGY = "multi_agent"


def proposal_to_analysis(
    proposal: TradeProposal,
    *,
    risk: GlobalRiskDecision | None = None,
    decision: OrchestratorDecision | None = None,
    verdict: JevVerdict | None = None,
) -> StrategyAnalysis:
    """Translate a deterministic agent proposal into the execution contract.

    The analysis keeps the agent's real timeframe. Only the derived watchlist
    row uses ``MULTI`` so one local/broker position is tracked per symbol.
    """

    reasons = [f"agent:{proposal.agent}", *proposal.reasons]
    if risk is not None:
        reasons.extend(risk.reasons)
    context: dict[str, Any] = {
        "proposal_id": proposal.proposal_id,
        "agent": proposal.agent,
        "agent_timeframe": proposal.timeframe,
        "quality_score": proposal.quality_score,
        "decision_id": decision.decision_id if decision is not None else None,
        "decision_priority": decision.priority if decision is not None else None,
        "risk_action": risk.details.get("action") if risk is not None else None,
        "size_multiplier": risk.size_multiplier if risk is not None else 1.0,
        "risk_details": dict(risk.details) if risk is not None else {},
        "ctrader_binding": dict(proposal.context.get("ctrader_binding") or {}),
        "jev": (
            {
                "probability": verdict.probability,
                "score_semantics": verdict.score_semantics,
                "decision_score": verdict.decision_score,
                "confidence": verdict.confidence,
                "source": verdict.source,
                "recommendation": verdict.recommendation,
                "size_multiplier": verdict.size_multiplier,
                "signals": dict(verdict.signals),
                "analyst": (
                    verdict.analyst.model_dump(mode="json")
                    if verdict.analyst is not None
                    else None
                ),
            }
            if verdict is not None
            else None
        ),
    }
    return StrategyAnalysis(
        symbol=proposal.symbol,
        timeframe=proposal.timeframe,
        strategy=MULTI_AGENT_STRATEGY,
        signal=proposal.direction,
        confidence=proposal.confidence,
        entry_price=proposal.entry,
        stop_loss=proposal.stop_loss,
        take_profit=proposal.take_profit,
        reasons=reasons,
        context=context,
    )


def derived_watchlist_item(item: WatchlistItem) -> WatchlistItem:
    """Return the one-position-per-symbol execution row for multi-agent mode."""

    params = dict(item.params)
    params.setdefault("source_timeframe", item.timeframe.upper())
    return item.model_copy(
        update={
            "timeframe": MULTI_AGENT_TIMEFRAME,
            "strategy": MULTI_AGENT_STRATEGY,
            "params": params,
        }
    )


def apply_size_multiplier(
    base_quantity: float,
    risk: GlobalRiskDecision | None,
) -> float:
    """Apply the Risk Gate/Jev multiplier, never increasing the base size."""

    base = max(0.0, float(base_quantity))
    if risk is None:
        return base
    if not risk.approved:
        return 0.0
    return base * max(0.0, min(1.0, float(risk.size_multiplier)))


def agent_budget_quantity_cap(
    quantity: float,
    *,
    config: EngineConfig,
    agent: str,
    equity: float | None,
    risk_per_unit: float,
) -> float:
    """Cap a quantity so open risk stays within the agent's budget."""

    if equity is None or float(equity) <= 0:
        return 0.0
    if risk_per_unit <= 0:
        return 0.0
    budget_pct = float(config.agent_risk_budget_pct.get(agent, 0.0))
    if budget_pct <= 0:
        return 0.0
    budget_amount = float(equity) * budget_pct / 100.0
    max_quantity = budget_amount / float(risk_per_unit)
    return max(0.0, min(float(quantity), max_quantity))


def multi_agent_quantity(
    base_quantity: float,
    *,
    config: EngineConfig,
    agent: str,
    equity: float | None,
    risk_per_unit: float,
    risk: GlobalRiskDecision | None,
) -> float:
    """Final multi-agent quantity: Risk Gate multiplier plus agent budget cap."""

    scaled = apply_size_multiplier(base_quantity, risk)
    return agent_budget_quantity_cap(
        scaled,
        config=config,
        agent=agent,
        equity=equity,
        risk_per_unit=risk_per_unit,
    )
