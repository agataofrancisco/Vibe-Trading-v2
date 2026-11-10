from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Iterable, Literal


@dataclass(frozen=True)
class AgentTradeResult:
    """One closed trade attributed to a multi-agent proposal."""

    agent: str
    pnl_r: float
    opened_at: datetime | None = None
    closed_at: datetime | None = None
    slippage_bps: float | None = None
    jev_probability: float | None = None
    win: bool | None = None


@dataclass(frozen=True)
class AgentMetrics:
    agent: str
    trades: int
    wins: int
    losses: int
    win_rate: float
    gross_profit_r: float
    gross_loss_r: float
    expectancy_r: float
    profit_factor: float | None
    max_drawdown_r: float
    avg_hold_minutes: float
    slippage_bps: float
    brier_score: float | None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def compute_agent_metrics(
    trades: Iterable[AgentTradeResult],
    *,
    agent: str | None = None,
) -> AgentMetrics:
    rows = list(trades)
    resolved_agent = agent or (rows[0].agent if rows else "")
    trades_count = len(rows)
    if trades_count == 0:
        return AgentMetrics(
            agent=resolved_agent,
            trades=0,
            wins=0,
            losses=0,
            win_rate=0.0,
            gross_profit_r=0.0,
            gross_loss_r=0.0,
            expectancy_r=0.0,
            profit_factor=None,
            max_drawdown_r=0.0,
            avg_hold_minutes=0.0,
            slippage_bps=0.0,
            brier_score=None,
        )

    wins = sum(1 for trade in rows if _is_win(trade))
    losses = sum(1 for trade in rows if trade.pnl_r < 0)
    gross_profit = sum(max(0.0, trade.pnl_r) for trade in rows)
    gross_loss = abs(sum(min(0.0, trade.pnl_r) for trade in rows))
    total_r = sum(trade.pnl_r for trade in rows)

    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for trade in rows:
        cumulative += trade.pnl_r
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)

    holds = [
        (trade.closed_at - trade.opened_at).total_seconds() / 60.0
        for trade in rows
        if trade.opened_at is not None and trade.closed_at is not None
    ]
    slippages = [
        float(trade.slippage_bps)
        for trade in rows
        if trade.slippage_bps is not None
    ]
    brier_values = [
        (float(trade.jev_probability) - (1.0 if _is_win(trade) else 0.0)) ** 2
        for trade in rows
        if trade.jev_probability is not None
    ]

    return AgentMetrics(
        agent=resolved_agent,
        trades=trades_count,
        wins=wins,
        losses=losses,
        win_rate=wins / trades_count,
        gross_profit_r=gross_profit,
        gross_loss_r=gross_loss,
        expectancy_r=total_r / trades_count,
        profit_factor=(gross_profit / gross_loss) if gross_loss > 0 else None,
        max_drawdown_r=max_drawdown,
        avg_hold_minutes=(sum(holds) / len(holds)) if holds else 0.0,
        slippage_bps=(sum(slippages) / len(slippages)) if slippages else 0.0,
        brier_score=(sum(brier_values) / len(brier_values)) if brier_values else None,
    )


def _is_win(trade: AgentTradeResult) -> bool:
    if trade.win is not None:
        return bool(trade.win)
    return trade.pnl_r > 0


@dataclass(frozen=True)
class EdgeFeedback:
    agent: str
    action: Literal["ok", "reduce", "disable", "recover"]
    size_multiplier: float
    quality_multiplier: float
    disable_agent: bool
    jev_advisory_only: bool
    reasons: list[str] = field(default_factory=list)
    metrics: AgentMetrics | None = None

    def to_dict(self) -> dict[str, object]:
        payload = asdict(self)
        if self.metrics is not None:
            payload["metrics"] = self.metrics.to_dict()
        return payload


def evaluate_edge_degradation(
    agent: str,
    trades: Iterable[AgentTradeResult],
    *,
    operator_override: bool = False,
    currently_disabled: bool = False,
    window: int = 20,
    recovery_streak: int = 10,
) -> EdgeFeedback:
    rows = list(trades)
    window_rows = rows[-window:] if window > 0 else rows
    metrics = compute_agent_metrics(window_rows, agent=agent)
    all_metrics = compute_agent_metrics(rows, agent=agent)
    consecutive_positive = 0
    for trade in reversed(rows):
        if trade.pnl_r <= 0:
            break
        consecutive_positive += 1

    reasons: list[str] = []
    advisory_only = all_metrics.trades < 50 or all_metrics.brier_score is None

    if operator_override:
        reasons.append("operator_override")
        return EdgeFeedback(
            agent=agent,
            action="recover",
            size_multiplier=1.0,
            quality_multiplier=1.0,
            disable_agent=False,
            jev_advisory_only=advisory_only,
            reasons=reasons,
            metrics=metrics,
        )

    if currently_disabled and consecutive_positive >= recovery_streak:
        reasons.append("recovered_after_positive_streak")
        return EdgeFeedback(
            agent=agent,
            action="recover",
            size_multiplier=1.0,
            quality_multiplier=1.0,
            disable_agent=False,
            jev_advisory_only=advisory_only,
            reasons=reasons,
            metrics=metrics,
        )

    if metrics.trades >= window and metrics.expectancy_r < -0.2:
        reasons.append("expectancy_below_-0.2")
        return EdgeFeedback(
            agent=agent,
            action="disable",
            size_multiplier=0.0,
            quality_multiplier=0.0,
            disable_agent=True,
            jev_advisory_only=advisory_only,
            reasons=reasons,
            metrics=metrics,
        )

    if metrics.trades >= window and metrics.expectancy_r < 0:
        reasons.append("expectancy_below_0")
        return EdgeFeedback(
            agent=agent,
            action="reduce",
            size_multiplier=0.5,
            quality_multiplier=0.5,
            disable_agent=False,
            jev_advisory_only=advisory_only,
            reasons=reasons,
            metrics=metrics,
        )

    if metrics.trades < window:
        reasons.append("insufficient_sample")
    else:
        reasons.append("healthy_edge")
    return EdgeFeedback(
        agent=agent,
        action="ok",
        size_multiplier=1.0,
        quality_multiplier=1.0,
        disable_agent=False,
        jev_advisory_only=advisory_only,
        reasons=reasons,
        metrics=metrics,
    )


def apply_quality_feedback(quality_score: float, feedback: EdgeFeedback) -> float:
    return max(0.0, min(100.0, float(quality_score) * feedback.quality_multiplier))
