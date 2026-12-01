from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable

from backend.domain.agent_models import GlobalRiskDecision, JevVerdict, TradeProposal
from backend.domain.models import EngineConfig, utcnow_naive


@dataclass(frozen=True)
class EquitySnapshot:
    equity: float
    balance: float | None = None
    recorded_at: datetime = field(default_factory=utcnow_naive)


@dataclass
class EquityTracker:
    snapshots: list[EquitySnapshot] = field(default_factory=list)

    def record(
        self,
        equity: float,
        *,
        balance: float | None = None,
        recorded_at: datetime | None = None,
    ) -> EquitySnapshot:
        value = float(equity)
        if value <= 0:
            raise ValueError("Equity must be positive.")
        snapshot = EquitySnapshot(
            equity=value,
            balance=balance,
            recorded_at=recorded_at or utcnow_naive(),
        )
        self.snapshots.append(snapshot)
        return snapshot

    @property
    def high_water_mark(self) -> float | None:
        if not self.snapshots:
            return None
        return max(snapshot.equity for snapshot in self.snapshots)

    @property
    def current_equity(self) -> float | None:
        if not self.snapshots:
            return None
        return self.snapshots[-1].equity

    def drawdown_pct(self, current_equity: float | None = None) -> float | None:
        hwm = self.high_water_mark
        current = self.current_equity if current_equity is None else float(current_equity)
        if hwm is None or current is None or hwm <= 0:
            return None
        return max(0.0, (hwm - current) / hwm * 100.0)

    def to_details(self, current_equity: float | None = None) -> dict[str, Any]:
        return {
            "high_water_mark": self.high_water_mark,
            "current_equity": (
                self.current_equity if current_equity is None else float(current_equity)
            ),
            "drawdown_pct": self.drawdown_pct(current_equity),
            "snapshots": len(self.snapshots),
        }


@dataclass(frozen=True)
class PositionRisk:
    symbol: str
    direction: str
    risk_amount: float
    agent: str = ""
    notional: float | None = None


@dataclass(frozen=True)
class KillSwitchEvent:
    reason: str
    actor: str
    symbol: str | None
    details: dict[str, Any] = field(default_factory=dict)
    triggered_at: datetime = field(default_factory=utcnow_naive)


@dataclass
class RiskGateContext:
    symbol: str
    config: EngineConfig
    equity: float | None = None
    equity_history: list[EquitySnapshot] = field(default_factory=list)
    positions: list[PositionRisk] | None = None
    agent_risk_used: dict[str, float] = field(default_factory=dict)
    agent_daily_risk_used: dict[str, float] = field(default_factory=dict)
    consecutive_losses: dict[str, int] = field(default_factory=dict)
    trades_today: dict[str, int] = field(default_factory=dict)
    stops_today: int = 0  # stop-loss exits today on context.symbol only
    spread_bps: float | None = None
    daily_loss_pct: float | None = None
    is_exit: bool = False
    manual_kill_switch: bool = False
    repeated_incidents: bool = False
    data_integrity_ok: bool = True
    kill_switch_sink: Callable[[KillSwitchEvent], None] | None = None


def _reject(
    decision: GlobalRiskDecision,
    reason: str,
    *,
    details: dict[str, Any] | None = None,
) -> GlobalRiskDecision:
    decision.approved = False
    decision.size_multiplier = 0.0
    decision.reasons.append(f"reject:{reason}")
    decision.details["action"] = "reject"
    if details:
        decision.details.update(details)
    return decision


def _trigger_kill_switch(
    context: RiskGateContext,
    decision: GlobalRiskDecision,
    *,
    reason: str,
    actor: str,
    details: dict[str, Any],
) -> None:
    decision.kill_switch_triggered = True
    decision.details["kill_switch_reason"] = reason
    if not context.config.kill_switch:
        context.config.kill_switch = True
        event = KillSwitchEvent(
            reason=reason,
            actor=actor,
            symbol=context.symbol,
            details=dict(details),
        )
        decision.details["kill_switch_event"] = {
            "reason": event.reason,
            "actor": event.actor,
            "symbol": event.symbol,
            "triggered_at": event.triggered_at.isoformat(),
        }
        if context.kill_switch_sink is not None:
            context.kill_switch_sink(event)


def _equity_details(context: RiskGateContext, equity: float) -> tuple[float, float]:
    history = [snapshot.equity for snapshot in context.equity_history]
    history.append(equity)
    hwm = max(history)
    drawdown = max(0.0, (hwm - equity) / hwm * 100.0) if hwm > 0 else 0.0
    return hwm, drawdown


def _groups_for_symbol(
    symbol: str,
    correlation_groups: dict[str, list[str]],
) -> list[str]:
    normalized = str(symbol).strip().upper()
    groups: list[str] = []
    for group, members in correlation_groups.items():
        if normalized in {str(member).strip().upper() for member in members}:
            groups.append(str(group))
    return groups


def _current_exposure(
    positions: Iterable[PositionRisk],
    *,
    symbols: set[str] | None = None,
) -> float:
    total = 0.0
    for position in positions:
        if symbols is not None and str(position.symbol).strip().upper() not in symbols:
            continue
        total += float(position.risk_amount)
    return total


def _agent_used(context: RiskGateContext, agent: str, positions: list[PositionRisk]) -> float:
    if agent in context.agent_risk_used:
        return float(context.agent_risk_used[agent])
    return sum(
        float(position.risk_amount)
        for position in positions
        if str(position.agent).strip().lower() == agent
    )


def evaluate_global_risk(
    proposal: TradeProposal,
    jev: JevVerdict,
    context: RiskGateContext,
) -> GlobalRiskDecision:
    decision = GlobalRiskDecision(
        approved=True,
        size_multiplier=1.0,
        details={
            "symbol": context.symbol,
            "agent": proposal.agent,
            "timeframe": proposal.timeframe,
        },
    )

    if context.is_exit:
        decision.approved = True
        decision.size_multiplier = 1.0
        decision.kill_switch_triggered = bool(
            context.manual_kill_switch or context.config.kill_switch
        )
        decision.reasons.append("exit_allowed")
        decision.details["action"] = "exit"
        return decision

    if context.equity is None or float(context.equity) <= 0:
        return _reject(decision, "equity_unavailable")

    equity = float(context.equity)
    hwm, drawdown_pct = _equity_details(context, equity)
    decision.details.update(
        {
            "equity": equity,
            "high_water_mark": hwm,
            "drawdown_pct": drawdown_pct,
        }
    )

    trigger_reason: str | None = None
    trigger_actor = "system"
    if context.manual_kill_switch:
        trigger_reason = "manual"
        trigger_actor = "operator"
    elif context.config.kill_switch:
        trigger_reason = "config"
    elif drawdown_pct >= context.config.max_drawdown_from_hwm_pct:
        trigger_reason = "drawdown_limit"
    elif (
        context.daily_loss_pct is not None
        and context.daily_loss_pct >= context.config.daily_loss_limit_pct
    ):
        trigger_reason = "daily_loss_limit"
    elif not context.data_integrity_ok:
        trigger_reason = "data_integrity_failure"
    elif context.repeated_incidents:
        trigger_reason = "repeated_incidents"

    if trigger_reason is not None:
        _trigger_kill_switch(
            context,
            decision,
            reason=trigger_reason,
            actor=trigger_actor,
            details={
                "equity": equity,
                "high_water_mark": hwm,
                "drawdown_pct": drawdown_pct,
                "daily_loss_pct": context.daily_loss_pct,
            },
        )
        return _reject(decision, f"kill_switch:{trigger_reason}")

    max_stops = int(getattr(context.config, "max_daily_stops_per_symbol", 0) or 0)
    if max_stops > 0 and int(context.stops_today) >= max_stops:
        return _reject(
            decision,
            "symbol_daily_stop_limit",
            details={
                "symbol": context.symbol,
                "stops_today": int(context.stops_today),
                "max_daily_stops_per_symbol": max_stops,
            },
        )

    if context.positions is None:
        return _reject(decision, "positions_unavailable")
    positions = list(context.positions)

    if context.spread_bps is None:
        return _reject(decision, "spread_unavailable")
    if float(context.spread_bps) > context.config.max_spread_bps:
        return _reject(
            decision,
            "spread_too_wide",
            details={"spread_bps": context.spread_bps},
        )

    # A low-confidence reject refused by the veto policy keeps its (low)
    # probability for observability; it must not be re-vetoed through it.
    veto_refused = jev.signals.get("veto_class") == "override_low_confidence"
    below_probability = jev.probability < context.config.jev_min_probability and not veto_refused
    if jev.recommendation == "reject" or below_probability:
        return _reject(decision, "jev_reject", details={"jev_probability": jev.probability})
    if jev.size_multiplier <= 0:
        return _reject(decision, "jev_zero_size")

    agent = str(proposal.agent).strip().lower()
    if not context.config.agent_enabled.get(agent, False):
        return _reject(decision, "agent_disabled")

    loss_limit = int(context.config.agent_max_consecutive_losses.get(agent, 0))
    loss_streak = max(0, int(context.consecutive_losses.get(agent, 0)))
    if loss_limit > 0 and loss_streak >= loss_limit:
        return _reject(
            decision,
            "agent_loss_streak_pause",
            details={"consecutive_losses": loss_streak, "loss_streak_limit": loss_limit},
        )

    if len(positions) >= context.config.max_open_positions:
        return _reject(decision, "max_open_positions")
    symbol_positions = [
        position
        for position in positions
        if str(position.symbol).strip().upper() == str(context.symbol).strip().upper()
    ]
    if len(symbol_positions) >= context.config.max_positions_per_symbol:
        return _reject(decision, "symbol_position_exists")

    agent_positions = [
        position
        for position in positions
        if str(position.agent).strip().lower() == agent
    ]
    if len(agent_positions) >= context.config.agent_max_concurrent.get(agent, 0):
        return _reject(decision, "agent_concurrent_cap")

    if context.trades_today.get(agent, 0) >= context.config.agent_max_trades_per_day.get(
        agent, 0
    ):
        return _reject(decision, "agent_daily_trade_cap")
    if sum(context.trades_today.values()) >= context.config.max_daily_trades:
        return _reject(decision, "global_daily_trade_cap")

    budget_pct = context.config.agent_risk_budget_pct.get(agent, 0.0)
    if budget_pct <= 0:
        return _reject(decision, "agent_budget_missing")
    trade_pct = float(
        (getattr(context.config, "agent_trade_risk_pct", None) or {}).get(agent, budget_pct)
    )
    requested_risk = equity * (trade_pct / 100.0) * float(jev.size_multiplier)
    if requested_risk <= 0:
        return _reject(decision, "requested_risk_zero")

    daily_budget_pct = float(
        context.config.agent_daily_risk_budget_pct.get(agent, budget_pct)
    )
    daily_budget = equity * (daily_budget_pct / 100.0)
    daily_used = max(0.0, float(context.agent_daily_risk_used.get(agent, 0.0)))
    if daily_budget <= 0:
        return _reject(decision, "agent_daily_risk_budget_missing")
    if daily_used >= daily_budget:
        return _reject(
            decision,
            "agent_daily_risk_budget_exhausted",
            details={"agent_daily_risk_used": daily_used, "agent_daily_risk_budget": daily_budget},
        )

    size_multiplier = 1.0
    reasons: list[str] = []

    if daily_used + requested_risk > daily_budget:
        available = daily_budget - daily_used
        size_multiplier = min(size_multiplier, available / requested_risk)
        reasons.append("agent_daily_risk_budget_reduced")

    current_total = _current_exposure(positions)
    total_limit = equity * (context.config.max_total_exposure_pct / 100.0)
    if current_total >= total_limit:
        return _reject(
            decision,
            "total_exposure_limit",
            details={"current_exposure": current_total, "total_limit": total_limit},
        )
    if current_total + requested_risk > total_limit:
        available = total_limit - current_total
        size_multiplier = min(size_multiplier, available / requested_risk)
        reasons.append("total_exposure_reduced")

    correlated_pct = 0.0
    for group in _groups_for_symbol(context.symbol, context.config.correlation_groups):
        members = {
            str(member).strip().upper()
            for member in context.config.correlation_groups.get(group, [])
        }
        current_group = _current_exposure(positions, symbols=members)
        group_limit = equity * (context.config.max_correlated_exposure_pct / 100.0)
        group_after = current_group + requested_risk
        correlated_pct = max(correlated_pct, group_after / equity * 100.0)
        if current_group >= group_limit:
            return _reject(
                decision,
                "correlated_exposure_limit",
                details={"group": group, "current_group_exposure": current_group},
            )
        if group_after > group_limit:
            available = group_limit - current_group
            size_multiplier = min(size_multiplier, available / requested_risk)
            reasons.append(f"correlated_exposure_reduced:{group}")

    used_risk = _agent_used(context, agent, positions)
    agent_budget = equity * (float(budget_pct) / 100.0)
    if used_risk >= agent_budget:
        return _reject(
            decision,
            "agent_budget_exhausted",
            details={"agent_risk_used": used_risk, "agent_budget": agent_budget},
        )
    if used_risk + requested_risk > agent_budget:
        available = agent_budget - used_risk
        size_multiplier = min(size_multiplier, available / requested_risk)
        reasons.append("agent_budget_reduced")

    size_multiplier = max(0.0, min(1.0, size_multiplier))
    if size_multiplier <= 0:
        return _reject(decision, "size_multiplier_zero")

    final_risk = requested_risk * size_multiplier
    effective_multiplier = max(
        0.0,
        min(1.0, float(jev.size_multiplier) * size_multiplier),
    )
    decision.approved = True
    decision.size_multiplier = effective_multiplier
    decision.reasons.extend(reasons)
    if effective_multiplier < 1.0:
        decision.reasons.append("reduce")
        decision.details["action"] = "reduce"
    else:
        decision.reasons.append("approve")
        decision.details["action"] = "approve"
    decision.details.update(
        {
            "requested_risk": requested_risk,
            "final_risk": final_risk,
            "risk_pct": final_risk / equity * 100.0,
            "total_exposure_pct": (current_total + final_risk) / equity * 100.0,
            "correlated_exposure_pct": correlated_pct,
            "agent_risk_used": used_risk,
            "agent_budget": agent_budget,
            "agent_budget_pct": budget_pct,
            "agent_daily_risk_used": daily_used,
            "agent_daily_risk_budget": daily_budget,
            "agent_daily_risk_budget_pct": daily_budget_pct,
            "open_positions": len(positions),
            "spread_bps": context.spread_bps,
            "daily_loss_pct": context.daily_loss_pct,
            "consecutive_losses": loss_streak,
            "loss_streak_limit": loss_limit,
        }
    )
    return decision
