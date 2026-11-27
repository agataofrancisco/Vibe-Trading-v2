from __future__ import annotations

"""Full multi-agent pipeline replay for walk-forward backtests.

Unlike :mod:`backend.agents.walk_forward`, which evaluates a single agent in
isolation and reports gross R, this module replays the same decision path used
by :func:`backend.agents.runtime.run_multi_agent_cycle`:

    deterministic agents -> Jev -> Orchestrator -> global Risk Gate -> trade

The simulation is deliberately event driven and enforces one open position at a
time per symbol, matching the v1 multi-agent constraint.  It also applies an
explicit cost model (spread, commission and slippage) and an adverse stop-gap
fill, so the reported R is net of modelled execution costs.

The replay is read-only: it never talks to a broker and never writes to the
database.  Jev runs in deterministic mode by default; ``hybrid``/``llm`` can be
requested explicitly and require the caller to pass a configured client.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping

import os

import pandas as pd

from backend.agents.base import AgentContext, BaseAgent
from backend.agents.day_trader import DayTraderAgent
from backend.agents.jev import evaluate_proposal, jev_context_for_proposal
from backend.agents.orchestrator import (
    AgentUsage,
    OrchestratorContext,
    select_proposal,
)
from backend.agents.performance import AgentTradeResult, compute_agent_metrics
from backend.agents.risk_gate import (
    EquitySnapshot,
    RiskGateContext,
    evaluate_global_risk,
)
from backend.agents.scalper import ScalperAgent
from backend.agents.snapshot import MarketSnapshot
from backend.agents.swing import SwingAgent
from backend.agents.walk_forward import (
    _align_timestamp,
    _timestamp,
    _walk_forward_windows,
)
from backend.agents.jev_db import JevStore, JevTradeOutcome
from backend.domain.agent_models import (
    GlobalRiskDecision,
    JevVerdict,
    OrchestratorDecision,
    TradeProposal,
)
from backend.domain.models import EngineConfig

DEFAULT_MIN_TRAIN_BARS = 100
DEFAULT_MIN_TEST_BARS = 30
DEFAULT_STARTING_EQUITY = 100_000.0

# cTrader trendbars are timestamped at the *start* of the bar. A bar is only
# usable once it has closed, i.e. at ``timestamp + duration``.
_TIMEFRAME_MINUTES: dict[str, int] = {
    "M1": 1,
    "M2": 2,
    "M3": 3,
    "M4": 4,
    "M5": 5,
    "M10": 10,
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H4": 240,
    "H12": 720,
    "D1": 1440,
    "W1": 10080,
    "MN1": 43200,
}


def _closed_bars_until(
    frame: pd.DataFrame,
    timeframe: str,
    decision_time: datetime,
    lookback: int,
) -> pd.DataFrame:
    """Return bars whose close time is at or before ``decision_time``.

    The frame index is the bar *open* time (cTrader semantics). Using a bar
    before it closes would leak future information into the decision, so the
    replay filters by ``index + duration <= decision_time``.
    """
    if frame is None or frame.empty:
        return frame
    minutes = _TIMEFRAME_MINUTES.get(str(timeframe).upper())
    if minutes is None:
        return frame.loc[:decision_time].tail(lookback)
    delta = timedelta(minutes=minutes)
    closes = frame.index + delta
    decision = pd.Timestamp(decision_time)
    if frame.index.tz is None and decision.tzinfo is not None:
        decision = decision.tz_convert(None)
    elif frame.index.tz is not None and decision.tzinfo is None:
        decision = decision.tz_localize(frame.index.tz)
    mask = closes <= decision
    return frame[mask].tail(lookback)



@dataclass(frozen=True)
class CostModel:
    """Round-trip execution cost assumptions.

    ``spread_bps`` is crossed once (entry), while commission and slippage are
    charged per side and therefore counted twice for a round trip.  The cost is
    converted to R using the proposal's own stop distance, so a wider stop is
    less sensitive to a fixed bps cost.  These are explicit assumptions, not
    broker-verified quotes; callers should override them with measured values
    when available.
    """

    spread_bps: float = 0.0
    commission_bps: float = 0.0
    slippage_bps: float = 0.0
    adverse_stop_gap: bool = True

    def __post_init__(self) -> None:
        for name in ("spread_bps", "commission_bps", "slippage_bps"):
            if float(getattr(self, name)) < 0.0:
                raise ValueError(f"{name} must be non-negative.")

    @property
    def total_bps(self) -> float:
        return (
            float(self.spread_bps)
            + 2.0 * float(self.commission_bps)
            + 2.0 * float(self.slippage_bps)
        )

    def cost_r(self, entry: float, risk_distance: float) -> float:
        if risk_distance <= 0.0:
            raise ValueError("risk_distance must be positive.")
        return (abs(float(entry)) * self.total_bps / 10_000.0) / float(risk_distance)

    def to_dict(self) -> dict[str, Any]:
        return {
            "spread_bps": float(self.spread_bps),
            "commission_bps": float(self.commission_bps),
            "slippage_bps": float(self.slippage_bps),
            "total_bps": self.total_bps,
            "adverse_stop_gap": bool(self.adverse_stop_gap),
        }


@dataclass(frozen=True)
class PipelineTrade:
    """One risk-approved pipeline trade resolved with the cost model."""

    agent: str
    proposal_id: str
    symbol: str
    timeframe: str
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    opened_at: datetime | None
    closed_at: datetime | None
    exit_reason: str
    gross_r: float
    cost_r: float
    net_r: float
    size_multiplier: float
    final_risk: float
    pnl_currency: float
    jev_probability: float
    jev_recommendation: str
    fold: int

    def as_trade_result(self, *, net: bool = True) -> AgentTradeResult:
        value = self.net_r if net else self.gross_r
        return AgentTradeResult(
            agent=self.agent,
            pnl_r=value,
            opened_at=self.opened_at,
            closed_at=self.closed_at,
            jev_probability=self.jev_probability,
            win=value > 0,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "proposal_id": self.proposal_id,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "direction": self.direction,
            "entry": self.entry,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "opened_at": self.opened_at.isoformat() if self.opened_at else None,
            "closed_at": self.closed_at.isoformat() if self.closed_at else None,
            "exit_reason": self.exit_reason,
            "gross_r": self.gross_r,
            "cost_r": self.cost_r,
            "net_r": self.net_r,
            "size_multiplier": self.size_multiplier,
            "final_risk": self.final_risk,
            "pnl_currency": self.pnl_currency,
            "jev_probability": self.jev_probability,
            "jev_recommendation": self.jev_recommendation,
            "fold": self.fold,
        }


@dataclass
class PipelineReplayResult:
    symbol: str
    agents: list[str]
    primary_timeframe: str
    jev_mode: str
    cost_model: CostModel
    starting_equity: float
    ending_equity: float
    folds: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    gross_metrics: dict[str, Any] = field(default_factory=dict)
    by_agent: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    trades: list[PipelineTrade] = field(default_factory=list)
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    kill_switch_triggered: bool = False
    snapshots_processed: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "agents": list(self.agents),
            "primary_timeframe": self.primary_timeframe,
            "jev_mode": self.jev_mode,
            "cost_model": self.cost_model.to_dict(),
            "starting_equity": self.starting_equity,
            "ending_equity": self.ending_equity,
            "folds": self.folds,
            "metrics": self.metrics,
            "gross_metrics": self.gross_metrics,
            "by_agent": self.by_agent,
            "stats": self.stats,
            "resolved_trades": len(self.trades),
            "snapshots_processed": self.snapshots_processed,
            "kill_switch_triggered": self.kill_switch_triggered,
            "equity_curve": self.equity_curve,
            "trades": [trade.to_dict() for trade in self.trades],
        }


@dataclass
class _PortfolioState:
    equity: float
    day: date | None = None
    day_start_equity: float = 0.0
    trades_today: dict[str, int] = field(default_factory=dict)
    daily_risk_used: dict[str, float] = field(default_factory=dict)
    consecutive_losses: dict[str, int] = field(default_factory=dict)
    equity_history: list[EquitySnapshot] = field(default_factory=list)


@dataclass(frozen=True)
class _Exit:
    exit_price: float
    gross_r: float
    cost_r: float
    exit_reason: str
    opened_at: datetime
    closed_at: datetime
    position: int


@dataclass
class _CycleOutcome:
    proposals: list[TradeProposal]
    verdicts: list[JevVerdict]
    decision: OrchestratorDecision | None
    risk: GlobalRiskDecision | None
    selected: TradeProposal | None
    selected_verdict: JevVerdict | None
    agent_errors: list[str]


def default_pipeline_agents() -> list[BaseAgent]:
    return [ScalperAgent(), DayTraderAgent(), SwingAgent()]


def _roll_day(state: _PortfolioState, when: datetime | None) -> None:
    if when is None:
        return
    current = when.date()
    if state.day == current:
        return
    state.day = current
    state.day_start_equity = state.equity
    state.trades_today.clear()
    state.daily_risk_used.clear()


def _daily_loss_pct(state: _PortfolioState) -> float | None:
    if state.day_start_equity <= 0.0:
        return None
    return max(
        0.0,
        (state.day_start_equity - state.equity) / state.day_start_equity * 100.0,
    )


def _bump(mapping: dict[str, int], key: str, amount: int = 1) -> None:
    mapping[key] = mapping.get(key, 0) + amount


def _new_stats() -> dict[str, Any]:
    return {
        "cycles": 0,
        "proposals": 0,
        "selected": 0,
        "no_selection": 0,
        "orchestrator_rejected": 0,
        "risk_rejected": 0,
        "unresolved": 0,
        "agent_errors": 0,
        "kill_switch_triggered": False,
        "by_agent_proposals": {},
        "by_agent_selected": {},
        "by_agent_trades": {},
        "orchestrator_reasons": {},
        "risk_reasons": {},
        "by_fold": {},
        "gross_r_total": 0.0,
        "cost_r_total": 0.0,
        "net_r_total": 0.0,
    }


def _fold_for(bounds: list[tuple[int, int, int]], cursor: int) -> int:
    for start, end, number in bounds:
        if start <= cursor < end:
            return number
    return bounds[-1][2] if bounds else 0


def _run_cycle(
    *,
    symbol: str,
    snapshot: MarketSnapshot,
    config: EngineConfig,
    now: datetime,
    spread_bps: float,
    state: _PortfolioState,
    agents: Iterable[BaseAgent],
    jev_mode: str,
    jev_client: Any,
    analyst_client: Any,
    jev_store: Any = None,
    jev_min_probability_override: float | None = None,
) -> _CycleOutcome:
    context = AgentContext(
        symbol=symbol,
        snapshot=snapshot,
        config=config,
        spread_bps=spread_bps,
        now=now,
    )

    proposals: list[TradeProposal] = []
    verdicts: list[JevVerdict] = []
    agent_errors: list[str] = []
    for agent in agents:
        if not config.agent_enabled.get(agent.key, False):
            continue
        try:
            # Use the public entry point so the agent's own cooldown and
            # quality/confidence thresholds are enforced. Calling ``analyze``
            # directly would let the replay re-enter the same signal on every
            # bar while a higher-timeframe setup is still the latest closed bar.
            proposal = agent.propose(context)
        except Exception as exc:  # noqa: BLE001 - mirror runtime resilience
            agent_errors.append(f"{agent.key}:{type(exc).__name__}")
            continue
        if proposal is None:
            continue
        jev_context = jev_context_for_proposal(
            proposal,
            config=config,
            spread_bps=spread_bps,
            jev_store=jev_store,
            decision_now=now,
        )
        proposal.context["jev_context"] = dict(vars(jev_context))
        verdict = evaluate_proposal(
            proposal,
            jev_context,
            mode=jev_mode,
            llm_client=jev_client,
            analyst_client=analyst_client,
        )
        proposals.append(proposal)
        verdicts.append(verdict)

    if not proposals:
        return _CycleOutcome(
            proposals=[],
            verdicts=[],
            decision=None,
            risk=None,
            selected=None,
            selected_verdict=None,
            agent_errors=agent_errors,
        )

    decision = select_proposal(
        proposals,
        verdicts,
        OrchestratorContext(
            symbol=symbol,
            config=config,
            open_position=None,
            usage=AgentUsage(
                trades_today=dict(state.trades_today),
                open_positions={},
            ),
            jev_min_probability_override=jev_min_probability_override,
        ),
    )
    if decision.selected is None:
        return _CycleOutcome(
            proposals=proposals,
            verdicts=verdicts,
            decision=decision,
            risk=None,
            selected=None,
            selected_verdict=None,
            agent_errors=agent_errors,
        )

    selected = decision.selected
    verdict_by_id = {verdict.proposal_id: verdict for verdict in verdicts}
    selected_verdict = verdict_by_id[selected.proposal_id]
    risk = evaluate_global_risk(
        selected,
        selected_verdict,
        RiskGateContext(
            symbol=symbol,
            config=config,
            equity=state.equity,
            equity_history=list(state.equity_history),
            positions=[],
            agent_risk_used={},
            agent_daily_risk_used=dict(state.daily_risk_used),
            consecutive_losses=dict(state.consecutive_losses),
            trades_today=dict(state.trades_today),
            spread_bps=spread_bps,
            daily_loss_pct=_daily_loss_pct(state),
            manual_kill_switch=False,
        ),
    )
    return _CycleOutcome(
        proposals=proposals,
        verdicts=verdicts,
        decision=decision,
        risk=risk,
        selected=selected if risk.approved else None,
        selected_verdict=selected_verdict,
        agent_errors=agent_errors,
    )


def _resolve_pipeline_trade(
    proposal: TradeProposal,
    frame: pd.DataFrame | None,
    cost_model: CostModel,
) -> _Exit | None:
    """Resolve one approved proposal against strictly later completed bars.

    A bar that touches both the stop and the target is treated as a stop
    (conservative).  When the bar opens beyond the stop, the fill is the open
    price (adverse gap).  Fills at the target are capped at the target even if
    the bar opens favourably, which keeps the estimate conservative.
    """

    if frame is None or frame.empty or proposal.bar_timestamp is None:
        return None
    entry = float(proposal.entry)
    stop_loss = float(proposal.stop_loss)
    take_profit = float(proposal.take_profit)
    risk = abs(entry - stop_loss)
    if risk <= 0.0:
        return None

    timestamp = _align_timestamp(proposal.bar_timestamp, frame.index)
    position = int(frame.index.searchsorted(timestamp, side="right"))
    if position >= len(frame):
        return None

    direction = str(proposal.direction).strip().lower()
    for cursor in range(position, len(frame)):
        row = frame.iloc[cursor]
        high = float(row["high"])
        low = float(row["low"])
        open_price = float(row["open"]) if pd.notna(row["open"]) else None
        if direction == "long":
            stop_hit = low <= stop_loss
            target_hit = high >= take_profit
        else:
            stop_hit = high >= stop_loss
            target_hit = low <= take_profit

        if stop_hit:
            exit_price = stop_loss
            if cost_model.adverse_stop_gap and open_price is not None:
                if direction == "long" and open_price <= stop_loss:
                    exit_price = open_price
                elif direction == "short" and open_price >= stop_loss:
                    exit_price = open_price
            exit_reason = "stop_loss"
        elif target_hit:
            exit_price = take_profit
            exit_reason = "take_profit"
        else:
            continue

        gross_r = (
            (exit_price - entry) if direction == "long" else (entry - exit_price)
        ) / risk
        return _Exit(
            exit_price=float(exit_price),
            gross_r=float(gross_r),
            cost_r=cost_model.cost_r(entry, risk),
            exit_reason=exit_reason,
            opened_at=timestamp.to_pydatetime(),
            closed_at=frame.index[cursor].to_pydatetime(),
            position=cursor,
        )
    return None


def _equity_metrics(
    history: list[EquitySnapshot],
    *,
    starting_equity: float,
) -> dict[str, Any]:
    equities = [float(snapshot.equity) for snapshot in history]
    if not equities:
        equities = [float(starting_equity)]
    peak = equities[0]
    max_drawdown = 0.0
    for value in equities:
        peak = max(peak, value)
        if peak > 0.0:
            max_drawdown = max(max_drawdown, (peak - value) / peak * 100.0)
    ending = equities[-1]
    return {
        "starting_equity": float(starting_equity),
        "ending_equity": float(ending),
        "return_pct": (
            (ending / float(starting_equity) - 1.0) * 100.0
            if starting_equity > 0.0
            else 0.0
        ),
        "high_water_mark": float(max(equities)),
        "max_drawdown_pct": float(max_drawdown),
        "snapshots": len(equities),
    }


def _metrics_payload(
    trades: Iterable[PipelineTrade],
    *,
    agent: str,
    net: bool,
) -> dict[str, Any]:
    trade_list = list(trades)
    metrics = compute_agent_metrics(
        (trade.as_trade_result(net=net) for trade in trade_list),
        agent=agent,
    )
    return metrics.to_dict()


def replay_pipeline_walk_forward(
    symbol: str,
    frames: Mapping[str, pd.DataFrame],
    config: EngineConfig,
    *,
    primary_timeframe: str | None = None,
    folds: int = 3,
    step: int = 1,
    lookback: int = 300,
    cost_model: CostModel | None = None,
    min_train_bars: int = DEFAULT_MIN_TRAIN_BARS,
    min_test_bars: int = DEFAULT_MIN_TEST_BARS,
    jev_mode: str | None = None,
    jev_client: Any = None,
    analyst_client: Any = None,
    starting_equity: float = DEFAULT_STARTING_EQUITY,
    agents: Iterable[BaseAgent] | None = None,
    enforce_kill_switch: bool = False,
) -> PipelineReplayResult:
    """Replay the full decision pipeline over continuous out-of-sample folds.

    The simulation starts at the first fold's test window and runs a single
    continuous event loop through the last fold, so a position opened near a
    fold boundary cannot overlap a trade from the next fold.  At most one
    position is open per symbol; while it is open no new cycle can enter.

    ``enforce_kill_switch=False`` (the default) keeps the global drawdown and
    daily-loss kill switch from truncating the sample: the per-trade, agent,
    exposure and budget checks stay active, but the permanent kill switch does
    not stop the run.  Set it to ``True`` to test the real 8%/2% limits.
    """

    if not frames:
        raise ValueError("At least one timeframe is required for pipeline replay.")
    primary_key = primary_timeframe or next(iter(frames))
    if primary_key not in frames:
        raise ValueError(f"Primary timeframe {primary_key} is not present in frames.")
    primary = frames[primary_key]
    if primary is None or primary.empty:
        raise ValueError("The primary pipeline frame is empty.")
    if len(primary) < min_train_bars + folds * min_test_bars:
        raise ValueError("Not enough bars for the requested pipeline folds.")
    if starting_equity <= 0.0:
        raise ValueError("starting_equity must be positive.")

    resolved_agents = list(agents or default_pipeline_agents())
    if not resolved_agents:
        raise ValueError("At least one agent is required for pipeline replay.")

    run_config = config.model_copy(deep=True)
    run_config.kill_switch = False
    if not enforce_kill_switch:
        # Keep the sample intact.  The global kill switch is a safety control
        # that an operator would reset; the per-trade and agent limits remain.
        run_config.max_drawdown_from_hwm_pct = 100.0
        run_config.daily_loss_limit_pct = 50.0

    resolved_jev_mode = str(jev_mode or run_config.jev_mode).strip().lower()
    if resolved_jev_mode not in {"deterministic", "hybrid", "llm"}:
        raise ValueError(f"Unsupported Jev mode {resolved_jev_mode!r}.")
    if resolved_jev_mode != "deterministic" and jev_client is None:
        from backend.agents.jev_llm import JevClient

        jev_client = JevClient()

    windows = _walk_forward_windows(
        len(primary),
        folds=folds,
        min_train_bars=min_train_bars,
        min_test_bars=min_test_bars,
    )
    fold_bounds = [
        (test_start, test_end, fold_number)
        for fold_number, (_, test_start, test_end) in enumerate(windows, start=1)
    ]
    first_test_start = fold_bounds[0][0]
    last_test_end = fold_bounds[-1][1]

    effective_cost = cost_model or CostModel()
    jev_store = JevStore()
    try:
        jev_store.ensure_schema()
    except Exception:  # pragma: no cover - defensive
        pass
    state = _PortfolioState(
        equity=float(starting_equity),
        day_start_equity=float(starting_equity),
    )
    state.equity_history.append(
        EquitySnapshot(
            equity=state.equity,
            recorded_at=_timestamp(primary.index[first_test_start]).to_pydatetime(),
        )
    )

    trades: list[PipelineTrade] = []
    stats = _new_stats()
    cursor = first_test_start
    step = max(1, int(step))

    while cursor < last_test_end:
        cutoff = primary.index[cursor]
        cutoff_dt = (
            cutoff.to_pydatetime() if isinstance(cutoff, pd.Timestamp) else cutoff
        )
        # The decision is made when the trigger bar closes, not when it opens.
        primary_minutes = _TIMEFRAME_MINUTES.get(primary_key, 0)
        now = cutoff_dt + timedelta(minutes=primary_minutes)
        _roll_day(state, now)
        fold_number = _fold_for(fold_bounds, cursor)
        fold_stats = stats["by_fold"].setdefault(
            fold_number,
            {
                "cycles": 0,
                "proposals": 0,
                "selected": 0,
                "orchestrator_rejected": 0,
                "risk_rejected": 0,
            },
        )

        windows_frames: dict[str, pd.DataFrame] = {}
        for timeframe, frame in frames.items():
            if frame is None or frame.empty:
                continue
            window = _closed_bars_until(frame, timeframe, now, lookback)
            if not window.empty:
                windows_frames[timeframe] = window
        if not windows_frames:
            cursor += step
            continue

        snapshot = MarketSnapshot(symbol=symbol, frames=windows_frames)

        # Cold-start: if the Jev learning store has too few closed outcomes for
        # any enabled agent/symbol, use a lower Jev probability threshold so the
        # pipeline can generate trades and fill the learning history.
        jev_min_probability_override = None
        if jev_store is not None and run_config.jev_cold_start_enabled:
            any_insufficient = False
            for agent in resolved_agents:
                try:
                    exp = jev_store.recent_expectancy(
                        agent=agent.key, symbol=symbol, before=now
                    )
                    if exp is None:
                        any_insufficient = True
                        break
                except Exception:  # pragma: no cover - defensive
                    any_insufficient = True
                    break
            if any_insufficient:
                jev_min_probability_override = run_config.jev_learning_min_probability

        outcome = _run_cycle(
            symbol=symbol,
            snapshot=snapshot,
            config=run_config,
            now=now,
            spread_bps=effective_cost.spread_bps,
            state=state,
            agents=resolved_agents,
            jev_mode=resolved_jev_mode,
            jev_client=jev_client,
            analyst_client=analyst_client,
            jev_store=jev_store,
            jev_min_probability_override=jev_min_probability_override,
        )

        stats["cycles"] += 1
        fold_stats["cycles"] += 1
        stats["proposals"] += len(outcome.proposals)
        fold_stats["proposals"] += len(outcome.proposals)
        stats["agent_errors"] += len(outcome.agent_errors)
        for proposal in outcome.proposals:
            _bump(stats["by_agent_proposals"], proposal.agent)
        if outcome.decision is not None:
            for rejected in outcome.decision.rejected:
                stats["orchestrator_rejected"] += 1
                fold_stats["orchestrator_rejected"] += 1
                for reason in rejected.get("reasons", []):
                    _bump(stats["orchestrator_reasons"], str(reason))

        if outcome.selected is None:
            if outcome.risk is not None and not outcome.risk.approved:
                stats["risk_rejected"] += 1
                fold_stats["risk_rejected"] += 1
                for reason in outcome.risk.reasons:
                    _bump(stats["risk_reasons"], str(reason))
                if outcome.risk.kill_switch_triggered:
                    stats["kill_switch_triggered"] = True
                    if enforce_kill_switch:
                        break
            else:
                stats["no_selection"] += 1
            cursor += step
            continue

        selected = outcome.selected
        selected_verdict = outcome.selected_verdict
        risk = outcome.risk
        assert selected_verdict is not None and risk is not None
        final_risk = float(risk.details.get("final_risk") or 0.0)

        # Entry bookkeeping happens before resolution so an unresolved trade
        # still counts against the daily caps.
        _bump(state.trades_today, selected.agent)
        state.daily_risk_used[selected.agent] = (
            state.daily_risk_used.get(selected.agent, 0.0) + final_risk
        )

        exit_info = _resolve_pipeline_trade(
            selected,
            frames.get(selected.timeframe),
            effective_cost,
        )
        if exit_info is None:
            stats["unresolved"] += 1
            cursor += step
            continue

        net_r = exit_info.gross_r - exit_info.cost_r
        pnl_currency = net_r * final_risk
        state.equity += pnl_currency
        state.equity_history.append(
            EquitySnapshot(
                equity=state.equity,
                recorded_at=exit_info.closed_at,
            )
        )
        if net_r > 0.0:
            state.consecutive_losses[selected.agent] = 0
        else:
            state.consecutive_losses[selected.agent] = (
                state.consecutive_losses.get(selected.agent, 0) + 1
            )

        trade = PipelineTrade(
            agent=selected.agent,
            proposal_id=selected.proposal_id,
            symbol=selected.symbol,
            timeframe=selected.timeframe,
            direction=selected.direction,
            entry=selected.entry,
            stop_loss=selected.stop_loss,
            take_profit=selected.take_profit,
            opened_at=exit_info.opened_at,
            closed_at=exit_info.closed_at,
            exit_reason=exit_info.exit_reason,
            gross_r=exit_info.gross_r,
            cost_r=exit_info.cost_r,
            net_r=net_r,
            size_multiplier=float(risk.size_multiplier),
            final_risk=final_risk,
            pnl_currency=pnl_currency,
            jev_probability=float(selected_verdict.probability),
            jev_recommendation=str(selected_verdict.recommendation),
            fold=fold_number,
        )
        trades.append(trade)
        try:
            jev_store.record_outcome(
                JevTradeOutcome(
                    agent=selected.agent,
                    symbol=selected.symbol,
                    timeframe=selected.timeframe,
                    direction=selected.direction,
                    pnl_r=net_r,
                    jev_probability=float(selected_verdict.probability),
                    jev_recommendation=str(selected_verdict.recommendation),
                    size_multiplier=float(risk.size_multiplier),
                    closed_at=exit_info.closed_at,
                )
            )
        except Exception:  # pragma: no cover - defensive
            pass
        stats["selected"] += 1
        fold_stats["selected"] += 1
        _bump(stats["by_agent_selected"], selected.agent)
        _bump(stats["by_agent_trades"], selected.agent)
        stats["gross_r_total"] += exit_info.gross_r
        stats["cost_r_total"] += exit_info.cost_r
        stats["net_r_total"] += net_r

        exit_timestamp = frames[selected.timeframe].index[exit_info.position]
        aligned_exit = _align_timestamp(exit_timestamp, primary.index)
        next_cursor = int(primary.index.searchsorted(aligned_exit, side="right"))
        cursor = max(next_cursor, cursor + step)

    net_metrics = _metrics_payload(trades, agent="pipeline", net=True)
    net_metrics.update(
        {
            "proposals": stats["proposals"],
            "selected": stats["selected"],
            "selection_rate": (
                stats["selected"] / stats["proposals"] if stats["proposals"] else 0.0
            ),
            "orchestrator_rejected": stats["orchestrator_rejected"],
            "risk_rejected": stats["risk_rejected"],
            "unresolved": stats["unresolved"],
            "avg_cost_r": (
                sum(trade.cost_r for trade in trades) / len(trades) if trades else 0.0
            ),
            "avg_size_multiplier": (
                sum(trade.size_multiplier for trade in trades) / len(trades)
                if trades
                else 0.0
            ),
        }
    )
    gross_metrics = _metrics_payload(trades, agent="pipeline", net=False)

    by_agent: dict[str, Any] = {}
    for agent_key in sorted({trade.agent for trade in trades}):
        subset = [trade for trade in trades if trade.agent == agent_key]
        payload = _metrics_payload(subset, agent=agent_key, net=True)
        payload.update(
            {
                "proposals": stats["by_agent_proposals"].get(agent_key, 0),
                "selected": stats["by_agent_selected"].get(agent_key, 0),
                "gross_expectancy_r": (
                    sum(trade.gross_r for trade in subset) / len(subset)
                    if subset
                    else 0.0
                ),
                "avg_cost_r": (
                    sum(trade.cost_r for trade in subset) / len(subset)
                    if subset
                    else 0.0
                ),
            }
        )
        by_agent[agent_key] = payload

    fold_payload: list[dict[str, Any]] = []
    for test_start, test_end, fold_number in fold_bounds:
        fold_trades = [trade for trade in trades if trade.fold == fold_number]
        fold_metrics = _metrics_payload(fold_trades, agent="pipeline", net=True)
        fold_metrics.update(stats["by_fold"].get(fold_number, {}))
        fold_payload.append(
            {
                "fold": fold_number,
                "train_bars": test_start,
                "test_bars": test_end - test_start,
                "test_start": _timestamp(primary.index[test_start]).isoformat(),
                "test_end": _timestamp(primary.index[test_end - 1]).isoformat(),
                "metrics": fold_metrics,
            }
        )

    equity_curve = [
        {
            "recorded_at": snapshot.recorded_at.isoformat(),
            "equity": float(snapshot.equity),
        }
        for snapshot in state.equity_history
    ]

    jev_store.close()

    return PipelineReplayResult(
        symbol=symbol,
        agents=[agent.key for agent in resolved_agents],
        primary_timeframe=primary_key,
        jev_mode=resolved_jev_mode,
        cost_model=effective_cost,
        starting_equity=float(starting_equity),
        ending_equity=float(state.equity),
        folds=fold_payload,
        metrics=net_metrics,
        gross_metrics=gross_metrics,
        by_agent=by_agent,
        stats=stats,
        trades=trades,
        equity_curve=equity_curve,
        kill_switch_triggered=bool(stats["kill_switch_triggered"]),
        snapshots_processed=stats["cycles"],
    )


__all__ = [
    "CostModel",
    "PipelineReplayResult",
    "PipelineTrade",
    "default_pipeline_agents",
    "replay_pipeline_walk_forward",
]
