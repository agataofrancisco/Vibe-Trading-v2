"""Agent pipeline wired into :class:`backend.agents.global_replay.GlobalReplayEngine`.

The engine provides the global chronological event queue (all symbols); this
driver runs the runtime decision path (agents → Jev → orchestrator → Risk
Gate) on every close of the primary timeframe and simulates execution
causally:

* **Causal snapshot** — each timeframe only contributes bars whose close time
  (``open + duration``) is at or before the decision time.
* **Entry on the next bar** — an approved intent is filled at the *open* of
  the next primary bar of the same symbol, never at the signal close. If that
  open already gaps through the stop or the target, the intent is cancelled.
* **Bar-by-bar resolution** — open positions are checked only against bars
  that have closed; equity, loss streaks and the Jev learning store are
  updated at the moment a trade closes, never earlier.
* **Real risk context** — the Risk Gate receives the open positions and
  pending reservations, trades per day, daily risk used, loss streaks, the
  equity history and the daily loss.
* **Idempotency** — no two intents for the same ``proposal_id`` nor for the
  same ``symbol + agent + strategy_version + bar_close``.
* **Unresolved positions** — positions open at the end are reported with
  mark-to-market at the last close, and the ending equity includes the MTM.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable

import pandas as pd

from backend.agents.base import AgentContext, BaseAgent
from backend.agents.decision_trace import mark as _trace_mark
from backend.agents.decision_trace import record_cycle, stage_counts
from backend.agents.global_replay import GlobalReplayEngine
from backend.agents.jev import evaluate_proposal, jev_context_for_proposal
from backend.agents.orchestrator import AgentUsage, OrchestratorContext, select_proposal
from backend.agents.replay_bar_resolution import resolve_bar
from backend.agents.replay_state import PortfolioState
from backend.agents.replay_state import daily_loss_pct as _daily_loss_pct
from backend.agents.replay_state import roll_day as _roll_day
from backend.agents.risk_gate import (
    EquitySnapshot,
    PositionRisk,
    RiskGateContext,
    evaluate_global_risk,
)
from backend.agents.snapshot import MarketSnapshot
from backend.agents.veto_policy import apply_veto_policy
from backend.core.market_data_gateway import closed_bars as _closed_bars_until
from backend.core.timeframes import TIMEFRAME_MINUTES as _TIMEFRAME_MINUTES
from backend.domain.agent_models import GlobalRiskDecision, JevVerdict, TradeProposal
from backend.domain.models import EngineConfig
from backend.services.broker_reality import InstrumentReality, evaluate_entry_reality
from backend.services.setup_lifecycle import (
    SetupLifecycleStore,
    SetupState,
    setup_identity_for_proposal,
)


@dataclass
class ReplayTrade:
    """A replay trade with full decision lineage."""

    proposal_id: str
    agent: str
    symbol: str
    timeframe: str
    direction: str
    entry: float
    stop_loss: float
    take_profit: float
    opened_at: datetime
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
    duplicate_of: str | None = None
    signal_at: datetime | None = None
    planned_entry: float | None = None
    mtm_r: float | None = None
    mfe_r: float = 0.0
    mae_r: float = 0.0


@dataclass
class ReplayPipelineResult:
    """Result of a full agent-pipeline replay run."""

    symbol: str
    agents: list[str]
    primary_timeframe: str
    jev_mode: str
    starting_equity: float
    ending_equity: float
    trades: list[ReplayTrade] = field(default_factory=list)
    duplicates_rejected: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    event_count: int = 0
    unresolved: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    cancelled_intents: list[dict[str, Any]] = field(default_factory=list)
    orchestrator_rejections: list[dict[str, Any]] = field(default_factory=list)
    realized_equity: float = 0.0
    decision_traces: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _Intent:
    key: str
    proposal: TradeProposal
    verdict: JevVerdict
    risk: GlobalRiskDecision
    signal_at: datetime
    final_risk: float
    setup_id: str | None = None


@dataclass
class _OpenTrade:
    intent: _Intent
    entry: float
    opened_at: datetime
    opened_index: int
    size: float  # price units → currency, from planned risk distance
    quantity_lots: float | None = None
    broker_reality_applied: bool = False
    mfe_r: float = 0.0
    mae_r: float = 0.0


def _proposal_key(proposal: TradeProposal) -> str:
    """Idempotency key: proposal_id, or symbol+agent+strategy_version+bar_close."""
    if proposal.proposal_id:
        return f"proposal_id:{proposal.proposal_id}"
    bar = proposal.bar_timestamp.isoformat() if proposal.bar_timestamp else "unknown"
    return f"bar:{proposal.symbol}|{proposal.agent}|{proposal.strategy_version or 'unknown'}|{bar}"


def _bar_key(proposal: TradeProposal) -> str:
    bar = proposal.bar_timestamp.isoformat() if proposal.bar_timestamp else "unknown"
    return f"bar:{proposal.symbol}|{proposal.agent}|{proposal.strategy_version or 'unknown'}|{bar}"


def _naive(ts: Any) -> datetime:
    value = pd.Timestamp(ts)
    if value.tzinfo is not None:
        value = value.tz_convert("UTC").tz_localize(None)
    return value.to_pydatetime()


class ReplayPipelineDriver:
    """Drives the runtime pipeline inside the global replay (see module doc)."""

    def __init__(
        self,
        *,
        engine: GlobalReplayEngine,
        agents: Iterable[BaseAgent],
        config: EngineConfig,
        cost_model: Any,
        jev_mode: str = "deterministic",
        jev_client: Any = None,
        analyst_client: Any = None,
        jev_store: Any = None,
        starting_equity: float = 10.0,
        primary_timeframe: str | None = None,
        lookback: int = 300,
        decision_start: datetime | None = None,
        instrument_realities: dict[str, InstrumentReality] | None = None,
        require_broker_reality: bool = False,
        execution_latency_bars: int = 0,
        swap_cost_per_lot_per_day: float = 0.0,
        setup_store: SetupLifecycleStore | None = None,
        clock: Any = None,
    ) -> None:
        self.clock = clock
        self.engine = engine
        self.agents = list(agents)
        self.config = config
        self.cost_model = cost_model
        self.jev_mode = jev_mode
        self.jev_client = jev_client
        self.analyst_client = analyst_client
        self.jev_store = jev_store
        self.starting_equity = float(starting_equity)
        self.lookback = int(lookback)
        self.decision_start = _naive(decision_start) if decision_start is not None else None
        self.instrument_realities = {
            str(symbol).upper(): reality
            for symbol, reality in (instrument_realities or {}).items()
        }
        self.require_broker_reality = bool(require_broker_reality)
        self.execution_latency_bars = max(0, int(execution_latency_bars))
        self.swap_cost_per_lot_per_day = float(swap_cost_per_lot_per_day)
        self.setup_store = setup_store
        timeframes = list(engine.timeframes)
        if primary_timeframe is None:
            primary_timeframe = min(
                timeframes, key=lambda tf: _TIMEFRAME_MINUTES.get(str(tf).upper(), 10**9)
            )
        self.primary_timeframe = primary_timeframe
        self._primary_delta = timedelta(
            minutes=_TIMEFRAME_MINUTES.get(str(primary_timeframe).upper(), 15)
        )

        self.state = PortfolioState(
            equity=self.starting_equity,
            day_start_equity=self.starting_equity,
        )
        self._executed_keys: set[str] = set()
        self._pending: dict[str, list[_Intent]] = {}
        self._open: list[_OpenTrade] = []
        self._last_bar: dict[str, tuple[int, pd.DataFrame]] = {}
        self._stops_by_day: dict[tuple[Any, str], int] = {}  # (UTC date, symbol) -> stop exits

        self.trades: list[ReplayTrade] = []
        self.duplicates_rejected: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self.cancelled_intents: list[dict[str, Any]] = []
        self._orchestrator_reasons: dict[str, int] = {}
        self._orchestrator_rejected = 0
        self.orchestrator_rejections: list[dict[str, Any]] = []
        self.decision_traces: list[dict[str, Any]] = []  # one per proposal

        engine.on_signal_available = self._on_bar_close

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self) -> ReplayPipelineResult:
        result = self.engine.run()
        unresolved = self._mark_unresolved()
        mtm_pnl = sum(u["mtm_pnl_currency"] for u in unresolved)

        closed = [t for t in self.trades if t.closed_at is not None]
        wins = sum(1 for t in closed if t.net_r > 0)
        gross_profit = sum(max(0.0, t.net_r) for t in closed)
        gross_loss = abs(sum(min(0.0, t.net_r) for t in closed))
        equity_values = [float(snapshot.equity) for snapshot in self.state.equity_history]
        equity_peak = equity_values[0] if equity_values else self.starting_equity
        max_drawdown_currency = 0.0
        max_drawdown_pct = 0.0
        for equity in equity_values:
            equity_peak = max(equity_peak, equity)
            drawdown_currency = equity_peak - equity
            max_drawdown_currency = max(max_drawdown_currency, drawdown_currency)
            if equity_peak > 0:
                max_drawdown_pct = max(max_drawdown_pct, drawdown_currency / equity_peak * 100.0)
        metrics: dict[str, Any] = {
            "trades": len(closed),
            "duplicates_rejected": len(self.duplicates_rejected),
            "cancelled_intents": len(self.cancelled_intents),
            "decisions": len(self.decisions),
            "orchestrator_rejected": self._orchestrator_rejected,
            "orchestrator_reasons": dict(self._orchestrator_reasons),
            "decision_stages": stage_counts(self.decision_traces),
            "net_r_total": sum(t.net_r for t in closed),
            "gross_r_total": sum(t.gross_r for t in closed),
            "cost_r_total": sum(t.cost_r for t in closed),
            "expectancy_r": (sum(t.net_r for t in closed) / len(closed)) if closed else 0.0,
            "win_rate": (wins / len(closed)) if closed else 0.0,
            "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else None,
            "max_drawdown_r": self._max_drawdown(closed),
            "max_drawdown_currency": max_drawdown_currency,
            "max_drawdown_pct": max_drawdown_pct,
            "unresolved": len(unresolved),
            "mtm_pnl_currency": mtm_pnl,
            "event_count": result.get("event_count", 0),
            "execution_price_model": (
                "synthetic_bid_ask_from_ohlc"
                if self.instrument_realities
                else "ohlc_mid_approximation"
            ),
            "ohlc_approximation": True,
            "execution_latency_bars": self.execution_latency_bars,
            "swap_cost_per_lot_per_day": self.swap_cost_per_lot_per_day,
            "mean_mfe_r": (
                sum(t.mfe_r for t in closed) / len(closed) if closed else None
            ),
            "mean_mae_r": (
                sum(t.mae_r for t in closed) / len(closed) if closed else None
            ),
        }
        self.engine._equity = self.state.equity + mtm_pnl
        return ReplayPipelineResult(
            symbol=",".join(self.engine.symbols),
            agents=[a.key for a in self.agents],
            primary_timeframe=self.primary_timeframe,
            jev_mode=self.jev_mode,
            starting_equity=self.starting_equity,
            ending_equity=self.state.equity + mtm_pnl,
            realized_equity=self.state.equity,
            trades=self.trades,
            duplicates_rejected=self.duplicates_rejected,
            metrics=metrics,
            event_count=result.get("event_count", 0),
            unresolved=unresolved,
            decisions=self.decisions,
            cancelled_intents=self.cancelled_intents,
            orchestrator_rejections=self.orchestrator_rejections,
            decision_traces=self.decision_traces,
        )

    # ------------------------------------------------------------------
    # Engine callback
    # ------------------------------------------------------------------

    def _on_bar_close(self, payload: dict[str, Any]) -> None:
        symbol = payload.get("symbol")
        timeframe = payload.get("timeframe")
        idx = int(payload.get("index", -1))
        if timeframe != self.primary_timeframe or idx < 0 or not symbol:
            return
        df = self.engine._data.get(symbol, {}).get(timeframe)
        if df is None or idx >= len(df):
            return

        decision_time = _naive(df.index[idx]) + self._primary_delta
        if self.clock is not None:
            self.clock.advance_to(decision_time)
        _roll_day(self.state, decision_time)
        self._last_bar[symbol] = (idx, df)

        self._fill_pending(symbol, df, idx)
        self._update_open(symbol, df, idx)
        if self.decision_start is not None and decision_time < self.decision_start:
            return
        snapshot = self._build_snapshot(symbol, decision_time)
        self._run_pipeline_cycle(symbol, snapshot, decision_time)

    # ------------------------------------------------------------------
    # Execution simulation
    # ------------------------------------------------------------------

    def _fill_pending(self, symbol: str, df: pd.DataFrame, idx: int) -> None:
        intents = self._pending.pop(symbol, [])
        row = df.iloc[idx]
        open_price = float(row["open"])
        opened_at = _naive(df.index[idx])
        for intent in intents:
            elapsed = opened_at - intent.signal_at
            if elapsed < self._primary_delta * self.execution_latency_bars:
                self._pending.setdefault(symbol, []).append(intent)
                continue
            p = intent.proposal
            direction = str(p.direction).strip().lower()
            long = direction == "long"
            stop, target = float(p.stop_loss), float(p.take_profit)
            if (long and open_price <= stop) or (not long and open_price >= stop):
                self._cancel(intent, "entry_gap_through_stop", opened_at)
                continue
            if (long and open_price >= target) or (not long and open_price <= target):
                self._cancel(intent, "entry_gap_through_target", opened_at)
                continue
            planned_distance = abs(float(p.entry) - stop)
            if planned_distance <= 0 or intent.final_risk <= 0:
                self._cancel(intent, "invalid_risk_distance", opened_at)
                continue
            reality = self.instrument_realities.get(str(symbol).upper())
            if self.require_broker_reality and reality is None:
                self._cancel(intent, "broker_reality_unavailable", opened_at)
                continue
            if reality is not None:
                spread_bps = float(getattr(self.cost_model, "spread_bps", 0.0) or 0.0)
                spread = open_price * spread_bps / 10_000.0
                bid = open_price - spread / 2.0
                ask = open_price + spread / 2.0
                non_spread_bps = 2.0 * (
                    float(getattr(self.cost_model, "commission_bps", 0.0) or 0.0)
                    + float(getattr(self.cost_model, "slippage_bps", 0.0) or 0.0)
                )
                cost_per_lot = (
                    open_price
                    * non_spread_bps
                    / 10_000.0
                    * reality.cash_per_price_unit_per_lot
                )
                executable = evaluate_entry_reality(
                    reality=reality,
                    direction=direction,
                    bid=bid,
                    ask=ask,
                    stop_loss=stop,
                    take_profit=target,
                    risk_budget=intent.final_risk,
                    free_margin=max(0.0, self.state.equity),
                    round_trip_cost_per_lot=cost_per_lot,
                )
                if not executable.accepted or executable.quantity_lots is None:
                    self._cancel(
                        intent,
                        "broker_reality_rejected:"
                        + ",".join(executable.reason_codes),
                        opened_at,
                    )
                    continue
                self._open.append(
                    _OpenTrade(
                        intent=intent,
                        entry=executable.executable_price,
                        opened_at=opened_at,
                        opened_index=idx,
                        size=executable.quantity_lots
                        * reality.cash_per_price_unit_per_lot,
                        quantity_lots=executable.quantity_lots,
                        broker_reality_applied=True,
                    )
                )
                if self.setup_store is not None and intent.setup_id is not None:
                    self.setup_store.transition(intent.setup_id, SetupState.POSITION, now=opened_at)
                continue
            self._open.append(
                _OpenTrade(
                    intent=intent,
                    entry=open_price,
                    opened_at=opened_at,
                    opened_index=idx,
                    size=intent.final_risk / planned_distance,
                )
            )
            if self.setup_store is not None and intent.setup_id is not None:
                self.setup_store.transition(intent.setup_id, SetupState.POSITION, now=opened_at)

    def _cancel(self, intent: _Intent, reason: str, when: datetime) -> None:
        if intent.signal_at.date() == self.state.day:
            agent = intent.proposal.agent
            self.state.trades_today[agent] = max(0, self.state.trades_today.get(agent, 0) - 1)
            self.state.daily_risk_used[agent] = max(
                0.0, self.state.daily_risk_used.get(agent, 0.0) - intent.final_risk
            )
        self.cancelled_intents.append(
            {"proposal_id": intent.proposal.proposal_id, "reason": reason, "time": when.isoformat()}
        )
        if self.setup_store is not None and intent.setup_id is not None:
            record = self.setup_store.get(intent.setup_id)
            if record is not None and record["state"] in {SetupState.SIGNAL.value, SetupState.INTENT.value}:
                self.setup_store.transition(intent.setup_id, SetupState.INVALIDATED, now=when)

    def _update_open(self, symbol: str, df: pd.DataFrame, idx: int) -> None:
        row = df.iloc[idx]
        open_price = float(row["open"]) if pd.notna(row["open"]) else None
        high, low = float(row["high"]), float(row["low"])
        still_open: list[_OpenTrade] = []
        for trade in self._open:
            p = trade.intent.proposal
            if p.symbol != symbol:
                still_open.append(trade)
                continue
            direction = str(p.direction).strip().lower()
            executable_open = open_price
            executable_high = high
            executable_low = low
            if trade.broker_reality_applied:
                spread_bps = float(getattr(self.cost_model, "spread_bps", 0.0) or 0.0)
                reference = float(row["close"] if pd.notna(row["close"]) else trade.entry)
                half_spread = reference * spread_bps / 20_000.0
                side_adjustment = -half_spread if direction == "long" else half_spread
                executable_open = (
                    None if open_price is None else open_price + side_adjustment
                )
                executable_high = high + side_adjustment
                executable_low = low + side_adjustment
            risk_money = max(float(trade.intent.final_risk), 1e-12)
            if direction == "long":
                favorable_r = (executable_high - trade.entry) * trade.size / risk_money
                adverse_r = (executable_low - trade.entry) * trade.size / risk_money
            else:
                favorable_r = (trade.entry - executable_low) * trade.size / risk_money
                adverse_r = (trade.entry - executable_high) * trade.size / risk_money
            trade.mfe_r = max(trade.mfe_r, favorable_r)
            trade.mae_r = min(trade.mae_r, adverse_r)
            outcome = resolve_bar(
                direction,
                float(p.stop_loss),
                float(p.take_profit),
                executable_open,
                executable_high,
                executable_low,
                is_entry_bar=trade.opened_index == idx,
            )
            if outcome is None:
                still_open.append(trade)
                continue
            closed_at = _naive(df.index[idx]) + self._primary_delta
            self._close_trade(trade, outcome[0], outcome[1], closed_at)
        self._open = still_open

    def _cost_currency(self, trade: _OpenTrade) -> float:
        if self.cost_model is None:
            return 0.0
        if trade.broker_reality_applied:
            # Spread is already represented by executable Bid/Ask at entry.
            total_bps = 2.0 * (
                float(getattr(self.cost_model, "commission_bps", 0.0) or 0.0)
                + float(getattr(self.cost_model, "slippage_bps", 0.0) or 0.0)
            )
        else:
            total_bps = float(getattr(self.cost_model, "total_bps", 0.0) or 0.0)
        transaction_cost = abs(trade.entry) * total_bps / 10_000.0 * trade.size
        held_days = 0
        if trade.quantity_lots is not None:
            # Deterministic rollover approximation: one charge for every UTC
            # date boundary crossed. Broker-observed swap remains required for
            # T017/Q11 calibration.
            last = self._last_bar.get(trade.intent.proposal.symbol)
            if last is not None:
                current_time = _naive(last[1].index[last[0]])
                held_days = max(0, (current_time.date() - trade.opened_at.date()).days)
        swap_cost = (
            held_days
            * float(trade.quantity_lots or 0.0)
            * self.swap_cost_per_lot_per_day
        )
        return transaction_cost + swap_cost

    def _close_trade(
        self, trade: _OpenTrade, reason: str, exit_price: float, closed_at: datetime
    ) -> None:
        p = trade.intent.proposal
        sign = 1.0 if str(p.direction).strip().lower() == "long" else -1.0
        gross_pnl = (exit_price - trade.entry) * sign * trade.size
        cost = self._cost_currency(trade)
        pnl = gross_pnl - cost
        risk_money = trade.intent.final_risk
        gross_r = gross_pnl / risk_money
        cost_r = cost / risk_money
        net_r = pnl / risk_money

        self.state.equity += pnl
        self.state.equity_history.append(
            EquitySnapshot(equity=self.state.equity, balance=self.state.equity, recorded_at=closed_at)
        )
        if reason == "stop_loss":
            key = (closed_at.date(), p.symbol)
            self._stops_by_day[key] = self._stops_by_day.get(key, 0) + 1
        if net_r < 0:
            self.state.consecutive_losses[p.agent] = self.state.consecutive_losses.get(p.agent, 0) + 1
        else:
            self.state.consecutive_losses[p.agent] = 0
        self._record_outcome(trade, net_r, closed_at)
        self.trades.append(self._trade_row(trade, reason, closed_at, gross_r, cost_r, net_r, pnl))
        if self.setup_store is not None and trade.intent.setup_id is not None:
            self.setup_store.transition(trade.intent.setup_id, SetupState.CLOSED, now=closed_at)

    def _record_outcome(self, trade: _OpenTrade, net_r: float, closed_at: datetime) -> None:
        """Feed the Jev learning store only when the outcome becomes known."""
        if self.jev_store is None or not hasattr(self.jev_store, "record_outcome"):
            return
        from backend.agents.jev_db import JevTradeOutcome

        p = trade.intent.proposal
        self.jev_store.record_outcome(
            JevTradeOutcome(
                agent=p.agent,
                symbol=p.symbol,
                timeframe=p.timeframe,
                direction=str(p.direction).strip().lower(),
                pnl_r=net_r,
                jev_probability=float(trade.intent.verdict.probability),
                jev_recommendation=str(trade.intent.verdict.recommendation),
                size_multiplier=float(trade.intent.risk.size_multiplier),
                closed_at=closed_at,
            )
        )

    def _trade_row(
        self,
        trade: _OpenTrade,
        reason: str,
        closed_at: datetime | None,
        gross_r: float,
        cost_r: float,
        net_r: float,
        pnl: float,
        mtm_r: float | None = None,
    ) -> ReplayTrade:
        intent = trade.intent
        p = intent.proposal
        return ReplayTrade(
            proposal_id=p.proposal_id,
            agent=p.agent,
            symbol=p.symbol,
            timeframe=p.timeframe,
            direction=str(p.direction).strip().lower(),
            entry=trade.entry,
            stop_loss=float(p.stop_loss),
            take_profit=float(p.take_profit),
            opened_at=trade.opened_at,
            closed_at=closed_at,
            exit_reason=reason,
            gross_r=gross_r,
            cost_r=cost_r,
            net_r=net_r,
            size_multiplier=float(intent.risk.size_multiplier),
            final_risk=intent.final_risk,
            pnl_currency=pnl,
            jev_probability=float(intent.verdict.probability),
            jev_recommendation=str(intent.verdict.recommendation),
            fold=0,
            signal_at=intent.signal_at,
            planned_entry=float(p.entry),
            mtm_r=mtm_r,
            mfe_r=trade.mfe_r,
            mae_r=trade.mae_r,
        )

    def _mark_unresolved(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for trade in self._open:
            p = trade.intent.proposal
            last = self._last_bar.get(p.symbol)
            last_close = float(last[1].iloc[last[0]]["close"]) if last else trade.entry
            sign = 1.0 if str(p.direction).strip().lower() == "long" else -1.0
            mtm_pnl = (last_close - trade.entry) * sign * trade.size - self._cost_currency(trade)
            mtm_r = mtm_pnl / trade.intent.final_risk
            self.trades.append(
                self._trade_row(trade, "unresolved", None, 0.0, 0.0, 0.0, 0.0, mtm_r=mtm_r)
            )
            rows.append(
                {
                    "proposal_id": p.proposal_id,
                    "agent": p.agent,
                    "symbol": p.symbol,
                    "direction": str(p.direction).strip().lower(),
                    "entry": trade.entry,
                    "last_close": last_close,
                    "opened_at": trade.opened_at.isoformat(),
                    "mtm_r": mtm_r,
                    "mtm_pnl_currency": mtm_pnl,
                    "mfe_r": trade.mfe_r,
                    "mae_r": trade.mae_r,
                }
            )
        for symbol, intents in self._pending.items():
            for intent in intents:
                self.cancelled_intents.append(
                    {"proposal_id": intent.proposal.proposal_id, "reason": "end_of_data_before_fill", "time": None}
                )
        self._pending = {}
        return rows

    # ------------------------------------------------------------------
    # Decision cycle
    # ------------------------------------------------------------------

    def _build_snapshot(self, symbol: str, decision_time: datetime) -> MarketSnapshot:
        """Per timeframe, only bars whose close time is ≤ the decision time."""
        frames: dict[str, pd.DataFrame] = {}
        decision = pd.Timestamp(decision_time)
        for tf, df in self.engine._data.get(symbol, {}).items():
            if df is None or df.empty:
                continue
            closes = self._close_index(symbol, tf, df)
            if closes is None:  # unknown timeframe duration: generic filter
                window = _closed_bars_until(df, tf, decision_time, self.lookback)
            else:
                # Same rule as _closed_bars_until (close time <= decision),
                # via binary search on the precomputed, sorted close times.
                pos = int(closes.searchsorted(decision, side="right"))
                window = df.iloc[max(0, pos - self.lookback) : pos]
            if window is not None and not window.empty:
                frames[tf] = window
        return MarketSnapshot(symbol=symbol, frames=frames)

    def _close_index(self, symbol: str, tf: str, df: pd.DataFrame) -> pd.DatetimeIndex | None:
        key = (symbol, tf)
        cache = self.__dict__.setdefault("_close_cache", {})
        if key not in cache:
            minutes = _TIMEFRAME_MINUTES.get(str(tf).upper())
            if minutes is None or not df.index.is_monotonic_increasing:
                cache[key] = None
            else:
                index = df.index
                if index.tz is not None:
                    index = index.tz_convert("UTC").tz_localize(None)
                cache[key] = index + timedelta(minutes=minutes)
        return cache[key]

    def _positions(self) -> list[PositionRisk]:
        rows = [
            PositionRisk(
                symbol=t.intent.proposal.symbol,
                direction=str(t.intent.proposal.direction).strip().lower(),
                risk_amount=t.intent.final_risk,
                agent=t.intent.proposal.agent,
            )
            for t in self._open
        ]
        for intents in self._pending.values():  # reserved, not yet filled
            rows.extend(
                PositionRisk(
                    symbol=i.proposal.symbol,
                    direction=str(i.proposal.direction).strip().lower(),
                    risk_amount=i.final_risk,
                    agent=i.proposal.agent,
                )
                for i in intents
            )
        return rows

    def _run_pipeline_cycle(self, symbol: str, snapshot: MarketSnapshot, now: datetime) -> None:
        spread_bps = float(getattr(self.cost_model, "spread_bps", 0.0) or 0.0)
        context = AgentContext(
            symbol=symbol, snapshot=snapshot, config=self.config, spread_bps=spread_bps, now=now
        )
        proposals: list[TradeProposal] = []
        verdicts: list[JevVerdict] = []
        for agent in self.agents:
            if not self.config.agent_enabled.get(agent.key, False):
                continue
            try:
                proposal = agent.propose(context)
            except Exception:  # noqa: BLE001 - mirror runtime resilience
                continue
            if proposal is None:
                continue
            key = _proposal_key(proposal)
            if key in self._executed_keys or _bar_key(proposal) in self._executed_keys:
                self.duplicates_rejected.append(
                    {
                        "proposal_id": proposal.proposal_id,
                        "agent": proposal.agent,
                        "symbol": proposal.symbol,
                        "key": key,
                        "reason": "duplicate_rejected",
                        "time": now.isoformat(),
                    }
                )
                continue
            jev_context = jev_context_for_proposal(
                proposal,
                config=self.config,
                spread_bps=spread_bps,
                jev_store=self.jev_store,
                decision_now=now,
            )
            proposal.context["jev_context"] = dict(vars(jev_context))
            verdicts.append(apply_veto_policy(
                evaluate_proposal(
                    proposal,
                    jev_context,
                    mode=self.jev_mode,
                    llm_client=self.jev_client,
                    analyst_client=self.analyst_client,
                ), self.config.jev_veto_policy,
            ))
            proposals.append(proposal)

        if not proposals:
            return

        positions = self._positions()
        open_by_agent: dict[str, int] = {}
        for pos in positions:
            open_by_agent[pos.agent] = open_by_agent.get(pos.agent, 0) + 1
        decision = select_proposal(
            proposals,
            verdicts,
            OrchestratorContext(
                symbol=symbol,
                config=self.config,
                open_position=None,
                usage=AgentUsage(
                    trades_today=dict(self.state.trades_today), open_positions=open_by_agent
                ),
            ),
        )
        cycle = record_cycle(self.decision_traces, proposals, verdicts, decision, now)
        if decision.selected is None:
            self._orchestrator_rejected += 1
            for reason in decision.reasons:
                self._orchestrator_reasons[reason] = self._orchestrator_reasons.get(reason, 0) + 1
            for rej in decision.rejected:
                self.orchestrator_rejections.append(rej)
                for reason in rej.get("reasons", []):
                    self._orchestrator_reasons[reason] = self._orchestrator_reasons.get(reason, 0) + 1
            return
        selected = decision.selected
        selected_verdict = {v.proposal_id: v for v in verdicts}[selected.proposal_id]

        setup_id = None
        if self.setup_store is not None:
            opportunity_key = setup_identity_for_proposal(selected)
            claim = self.setup_store.claim_signal(opportunity_key, now=now)
            selected.context["setup_id"] = claim.setup_id
            selected.context["opportunity_key"] = opportunity_key
            if not claim.accepted:
                self.duplicates_rejected.append(
                    {
                        "proposal_id": selected.proposal_id,
                        "agent": selected.agent,
                        "symbol": selected.symbol,
                        "key": opportunity_key,
                        "reason": "duplicate_active_setup",
                        "time": now.isoformat(),
                    }
                )
                _trace_mark(cycle, selected.proposal_id, "duplicate_active_setup")
                return
            setup_id = claim.setup_id

        agent_risk_used: dict[str, float] = {}
        for pos in positions:
            agent_risk_used[pos.agent] = agent_risk_used.get(pos.agent, 0.0) + pos.risk_amount
        risk = evaluate_global_risk(
            selected,
            selected_verdict,
            RiskGateContext(
                symbol=symbol,
                config=self.config,
                equity=self.state.equity,
                equity_history=list(self.state.equity_history),
                positions=positions,
                agent_risk_used=agent_risk_used,
                agent_daily_risk_used=dict(self.state.daily_risk_used),
                consecutive_losses=dict(self.state.consecutive_losses),
                trades_today=dict(self.state.trades_today),
                stops_today=self._stops_by_day.get((now.date(), symbol), 0),
                spread_bps=spread_bps,
                daily_loss_pct=_daily_loss_pct(self.state),
                manual_kill_switch=False,
            ),
        )
        self.decisions.append(
            {
                "time": now.isoformat(),
                "symbol": symbol,
                "proposal_id": selected.proposal_id,
                "agent": selected.agent,
                "direction": str(selected.direction).strip().lower(),
                "entry": float(selected.entry),
                "stop_loss": float(selected.stop_loss),
                "take_profit": float(selected.take_profit),
                "approved": bool(risk.approved),
                "reasons": list(risk.reasons),
            }
        )
        _trace_mark(cycle, selected.proposal_id, "risk_approved" if risk.approved else "risk_rejected", risk.reasons)
        if not risk.approved:
            if self.setup_store is not None and setup_id is not None:
                self.setup_store.transition(setup_id, SetupState.INVALIDATED, now=now)
            return

        final_risk = float(risk.details.get("final_risk") or 0.0)
        key = _proposal_key(selected)
        self._executed_keys.add(key)
        self._executed_keys.add(_bar_key(selected))
        self._pending.setdefault(symbol, []).append(
            _Intent(
                key=key,
                proposal=selected,
                verdict=selected_verdict,
                risk=risk,
                signal_at=now,
                final_risk=final_risk,
                setup_id=setup_id,
            )
        )
        if self.setup_store is not None and setup_id is not None:
            self.setup_store.transition(setup_id, SetupState.INTENT, now=now)
        self.state.trades_today[selected.agent] = self.state.trades_today.get(selected.agent, 0) + 1
        self.state.daily_risk_used[selected.agent] = (
            self.state.daily_risk_used.get(selected.agent, 0.0) + final_risk
        )

    @staticmethod
    def _max_drawdown(trades: list[ReplayTrade]) -> float:
        cumulative = 0.0
        peak = 0.0
        max_dd = 0.0
        for t in sorted(trades, key=lambda x: x.closed_at or datetime.max):
            cumulative += t.net_r
            peak = max(peak, cumulative)
            max_dd = max(max_dd, peak - cumulative)
        return max_dd


__all__ = [
    "ReplayPipelineDriver",
    "ReplayPipelineResult",
    "ReplayTrade",
    "_proposal_key",
    "resolve_bar",
]
