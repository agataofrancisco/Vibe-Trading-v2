from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from backend.agents.base import AgentContext, BaseAgent
from backend.agents.day_trader import DayTraderAgent
from backend.agents.execution_bridge import proposal_to_analysis
from backend.agents.jev import JevContext, deterministic_verdict, evaluate_proposal
from backend.agents.jev_llm import JevClient
from backend.agents.orchestrator import (
    AgentUsage,
    OpenPosition,
    OrchestratorContext,
    select_proposal,
)
from backend.agents.risk_gate import (
    EquitySnapshot,
    KillSwitchEvent,
    PositionRisk,
    RiskGateContext,
    evaluate_global_risk,
)
from backend.agents.scalper import ScalperAgent
from backend.agents.snapshot import (
    DEFAULT_TIMEFRAMES,
    MarketSnapshot,
    build_market_snapshot,
    build_market_snapshot_async,
)
from backend.agents.swing import SwingAgent
from backend.domain.agent_models import (
    AgentCycleResult,
    JevVerdict,
    OrchestratorDecision,
    TradeProposal,
)
from backend.domain.models import EngineConfig, utcnow_naive
from backend.storage.agent_repositories import (
    create_agent_decision,
    create_agent_proposal,
    get_agent_proposal,
    update_agent_proposal_status,
)


def default_agents() -> tuple[BaseAgent, ...]:
    return (ScalperAgent(), DayTraderAgent(), SwingAgent())


def enabled_timeframes(config: EngineConfig, agents: Iterable[BaseAgent] | None = None) -> tuple[str, ...]:
    selected = list(agents or default_agents())
    frames: list[str] = []
    for agent in selected:
        if not config.agent_enabled.get(agent.key, False):
            continue
        for timeframe in agent.timeframes:
            if timeframe not in frames:
                frames.append(timeframe)
    return tuple(frames or DEFAULT_TIMEFRAMES)


def _evaluate_verdict(
    proposal: TradeProposal,
    *,
    config: EngineConfig,
    jev_client: Any,
    analyst_client: Any = None,
    context: JevContext | None = None,
) -> JevVerdict:
    try:
        return evaluate_proposal(
            proposal,
            context,
            mode=config.jev_mode,
            llm_client=jev_client,
            analyst_client=analyst_client,
        )
    except Exception:
        verdict = deterministic_verdict(proposal, context)
        return verdict.model_copy(
            update={
                "reasons": [*verdict.reasons, "jev_runtime_fallback"],
            }
        )


def _jev_context_for_proposal(
    proposal: TradeProposal,
    *,
    config: EngineConfig,
    spread_bps: float | None,
) -> JevContext:
    """Build a deterministic, price-free context for Jev.

    Agent features are already derived from the historical snapshot available at
    decision time.  This keeps the score useful without giving either Jev
    service executable prices or future information.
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
        # The best range is deliberately broad. Strategy-specific calibration
        # can refine it only after real out-of-sample evidence exists.
        # ``atr_pct`` is expressed as a percentage (0.5 means 0.5%), not a
        # decimal ratio.  Keep a deliberately broad target range until it is
        # calibrated from real out-of-sample data.
        volatility_fit = max(0.0, min(1.0, 1.0 - abs(float(atr_pct) - 0.5) / 2.0))
    if spread_bps is None or config.max_spread_bps <= 0:
        spread_quality = 0.0
    else:
        spread_quality = max(0.0, min(1.0, 1.0 - float(spread_bps) / config.max_spread_bps))
    return JevContext(
        regime_alignment=regime_alignment,
        session_alignment=session_alignment,
        volatility_fit=volatility_fit,
        spread_quality=spread_quality,
        # Kept neutral until a closed-trade, leakage-free performance feed is
        # wired into the runtime.
        recent_expectancy=0.0,
        regime=structure or None,
        atr_percentile=atr_pct,
    )


def run_multi_agent_cycle(
    symbol: str,
    config: EngineConfig,
    *,
    snapshot: MarketSnapshot | None = None,
    spread_bps: float | None = None,
    now: datetime | None = None,
    venue: str = "ctrader",
    alpaca_asset_class: str | None = None,
    agents: Iterable[BaseAgent] | None = None,
    jev_client: Any = None,
    analyst_client: Any = None,
    equity: float | None = None,
    equity_history: Iterable[EquitySnapshot] = (),
    positions: Iterable[PositionRisk] | None = None,
    agent_risk_used: dict[str, float] | None = None,
    agent_daily_risk_used: dict[str, float] | None = None,
    consecutive_losses: dict[str, int] | None = None,
    trades_today: dict[str, int] | None = None,
    open_position: OpenPosition | None = None,
    usage: AgentUsage | None = None,
    manual_override_proposal_id: str | None = None,
    daily_loss_pct: float | None = None,
    manual_kill_switch: bool = False,
    kill_switch_sink: Any = None,
) -> AgentCycleResult:
    """Run one deterministic multi-agent proposal/selection/risk cycle.

    Execution is deliberately outside this function. The returned analysis is
    only populated when Jev, the Orchestrator, and the global Risk Gate all
    approve the selected proposal.
    """

    normalized_symbol = str(symbol).strip().upper()
    selected_agents = list(agents or default_agents())
    cycle_now = now or utcnow_naive()
    if jev_client is None and str(config.jev_mode).strip().lower() != "deterministic":
        # Direct callers get a lazily-created client. The long-running engine
        # owns and reuses one client so the cache and circuit breaker persist
        # across cycles.
        jev_client = JevClient()
    if snapshot is None:
        snapshot = build_market_snapshot(
            normalized_symbol,
            enabled_timeframes(config, selected_agents),
            venue=venue,
            alpaca_asset_class=alpaca_asset_class,
        )

    context = AgentContext(
        symbol=normalized_symbol,
        snapshot=snapshot,
        config=config,
        spread_bps=spread_bps,
        now=cycle_now,
    )

    proposals: list[TradeProposal] = []
    verdicts: list[JevVerdict] = []
    agent_errors: list[str] = []
    for agent in selected_agents:
        if not config.agent_enabled.get(agent.key, False):
            continue
        try:
            proposal = agent.analyze(context)
        except Exception as exc:
            agent_errors.append(f"{agent.key}:{type(exc).__name__}")
            continue
        if proposal is None:
            continue
        jev_context = _jev_context_for_proposal(
            proposal,
            config=config,
            spread_bps=spread_bps,
        )
        # Persist exact, non-price inputs for replay and operator audit.
        proposal.context["jev_context"] = dict(vars(jev_context))
        verdict = _evaluate_verdict(
            proposal,
            config=config,
            jev_client=jev_client,
            analyst_client=analyst_client,
            context=jev_context,
        )
        proposals.append(proposal)
        verdicts.append(verdict)
        create_agent_proposal(proposal, verdict, status="proposed")

    if not proposals:
        return AgentCycleResult(
            symbol=normalized_symbol,
            proposals=[],
            verdicts=[],
            decision=None,
            risk=None,
            analysis=None,
            action_taken=False,
            summary="no_proposals" if not agent_errors else "no_proposals_with_errors",
        )

    orchestrator_context = OrchestratorContext(
        symbol=normalized_symbol,
        config=config,
        open_position=open_position,
        usage=usage or AgentUsage(),
        manual_override_proposal_id=manual_override_proposal_id,
    )
    decision = select_proposal(proposals, verdicts, orchestrator_context)

    for rejected in decision.rejected:
        proposal_id = str(rejected.get("proposal_id") or "")
        if not proposal_id:
            continue
        reasons = ",".join(str(item) for item in rejected.get("reasons", []))
        update_agent_proposal_status(proposal_id, "rejected", rejection_reason=reasons)

    if decision.selected is None:
        create_agent_decision(decision, None)
        return AgentCycleResult(
            symbol=normalized_symbol,
            proposals=proposals,
            verdicts=verdicts,
            decision=decision,
            risk=None,
            analysis=None,
            action_taken=False,
            summary="no_selection",
        )

    selected = decision.selected
    stored = get_agent_proposal(selected.proposal_id)
    if stored is not None and str(stored.get("status")) in {"executed", "closed"}:
        create_agent_decision(decision, None)
        return AgentCycleResult(
            symbol=normalized_symbol,
            proposals=proposals,
            verdicts=verdicts,
            decision=decision,
            risk=None,
            analysis=None,
            action_taken=False,
            summary="duplicate_proposal",
        )

    verdict_by_id = {verdict.proposal_id: verdict for verdict in verdicts}
    selected_verdict = verdict_by_id[selected.proposal_id]
    risk_context = RiskGateContext(
        symbol=normalized_symbol,
        config=config,
        equity=equity,
        equity_history=list(equity_history),
        positions=None if positions is None else list(positions),
        agent_risk_used=dict(agent_risk_used or {}),
        agent_daily_risk_used=dict(agent_daily_risk_used or {}),
        consecutive_losses=dict(consecutive_losses or {}),
        trades_today=dict(trades_today or {}),
        spread_bps=spread_bps,
        daily_loss_pct=daily_loss_pct,
        manual_kill_switch=manual_kill_switch,
        kill_switch_sink=kill_switch_sink,
    )
    risk = evaluate_global_risk(selected, selected_verdict, risk_context)
    create_agent_decision(decision, risk)

    if not risk.approved:
        update_agent_proposal_status(
            selected.proposal_id,
            "rejected",
            rejection_reason=",".join(risk.reasons),
        )
        return AgentCycleResult(
            symbol=normalized_symbol,
            proposals=proposals,
            verdicts=verdicts,
            decision=decision,
            risk=risk,
            analysis=None,
            action_taken=False,
            summary="risk_rejected",
        )

    update_agent_proposal_status(selected.proposal_id, "selected")
    analysis = proposal_to_analysis(
        selected,
        risk=risk,
        decision=decision,
        verdict=selected_verdict,
    )
    return AgentCycleResult(
        symbol=normalized_symbol,
        proposals=proposals,
        verdicts=verdicts,
        decision=decision,
        risk=risk,
        analysis=analysis,
        action_taken=False,
        summary=f"selected:{selected.proposal_id}",
    )


async def run_multi_agent_cycle_async(
    symbol: str,
    config: EngineConfig,
    *,
    snapshot: MarketSnapshot | None = None,
    **kwargs: Any,
) -> AgentCycleResult:
    """Async engine entry point that builds the multi-timeframe snapshot."""

    if snapshot is None:
        snapshot = await build_market_snapshot_async(
            symbol,
            enabled_timeframes(config, kwargs.get("agents")),
            venue=str(kwargs.get("venue") or "ctrader"),
            alpaca_asset_class=kwargs.get("alpaca_asset_class"),
        )
    return run_multi_agent_cycle(symbol, config, snapshot=snapshot, **kwargs)
