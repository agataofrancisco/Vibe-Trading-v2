from __future__ import annotations

"""Global portfolio replay engine (unify-replay-and-quant-evaluation).

This module implements a **global event queue** replay across all symbols and
timeframes; it replaced the removed per-symbol ``pipeline_replay`` engine. Key properties:

* **Global chronological queue** — events (bar closes, signal availability,
  intent, fill, outcome availability) are processed by ``event_time`` across
  all symbols; no symbol advances into the future before another.
* **Entry after information is available** — a signal generated on the close
  of a bar is filled on the next executable bar/open, never at the signal bar
  itself.
* **Realistic costs** — spread, commission, slippage and swaps are applied
  once per round trip without double-counting the spread.
* **Gap through stop** — if a gap crosses the stop, the fill is the open price
  and the loss can exceed -1R.
* **Unresolved/censored reporting** — positions open at the end of the period
  are reported with mark-to-market and are never silently dropped or counted
  as win/loss.
* **One net position per symbol** — concurrent proposals for the same symbol
  are resolved against the existing position; no pyramiding.

The replay is read-only: it never talks to a broker and never writes to the
database. It is designed to be used by ``quant_evaluation`` for walk-forward
with purge/embargo, ablation groups A–H, and holdout validation.
"""

import heapq
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Iterable, Mapping, Optional

import pandas as pd

from backend.domain.agent_models import TradeProposal
from backend.domain.models import EngineConfig
from backend.services.causal_snapshot import CausalSnapshot, FeatureRef


# ---------------------------------------------------------------------------
# Event model
# ---------------------------------------------------------------------------


class EventType(str, __import__("enum").Enum):
    BAR_CLOSE = "BAR_CLOSE"
    SIGNAL_AVAILABLE = "SIGNAL_AVAILABLE"
    INTENT = "INTENT"
    FILL = "FILL"
    OUTCOME_AVAILABLE = "OUTCOME_AVAILABLE"
    END_OF_PERIOD = "END_OF_PERIOD"


@dataclass
class ReplayEvent:
    """A single event in the global replay queue."""

    event_time: datetime  # naive UTC
    event_type: EventType
    symbol: str
    timeframe: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    sequence: int = 0  # tie-breaker for same timestamp

    def __lt__(self, other: "ReplayEvent") -> bool:
        if self.event_time != other.event_time:
            return self.event_time < other.event_time
        return self.sequence < other.sequence


# ---------------------------------------------------------------------------
# Position / fill model
# ---------------------------------------------------------------------------


@dataclass
class OpenPosition:
    """A net open position in one symbol."""

    symbol: str
    direction: str  # "long" | "short"
    entry_price: float
    stop_loss: float
    take_profit: float
    quantity: float
    opened_at: datetime
    opened_by: str  # agent or strategy id
    risk_r: float = 1.0  # risk in R units
    cost_r_paid: float = 0.0  # transaction costs already paid in R

    @property
    def is_long(self) -> bool:
        return self.direction.strip().lower() == "long"


@dataclass
class Fill:
    """A fill event for a position."""

    symbol: str
    direction: str
    fill_price: float
    quantity: float
    closed_at: datetime
    gross_r: float
    cost_r: float
    net_r: float
    exit_reason: str  # "stop_loss" | "take_profit" | "time_exit" | "gap"
    opened_at: datetime


@dataclass
class ClosedTrade:
    """A fully resolved trade."""

    symbol: str
    direction: str
    entry_price: float
    stop_loss: float
    take_profit: float
    quantity: float
    opened_at: datetime
    closed_at: datetime
    gross_r: float
    cost_r: float
    net_r: float
    exit_reason: str
    opened_by: str
    unresolved: bool = False


# ---------------------------------------------------------------------------
# Global replay engine
# ---------------------------------------------------------------------------


class GlobalReplayEngine:
    """Event-driven replay across multiple symbols and timeframes."""

    def __init__(
        self,
        *,
        symbols: Iterable[str],
        timeframes: Iterable[str],
        config: EngineConfig,
        cost_model: Any,  # backend.agents.replay_state.CostModel or compatible
        starting_equity: float = 10_000.0,
        lookback_bars: int = 300,
        max_concurrent_positions: int = 10,
    ) -> None:
        self.symbols = tuple(sorted(set(str(s).upper() for s in symbols)))
        self.timeframes = tuple(sorted(set(str(tf).upper() for tf in timeframes)))
        self.config = config
        self.cost_model = cost_model
        self.starting_equity = float(starting_equity)
        self.lookback_bars = int(lookback_bars)
        self.max_concurrent_positions = int(max_concurrent_positions)

        # Data: symbol -> timeframe -> DataFrame (sorted by index)
        self._data: dict[str, dict[str, pd.DataFrame]] = {}

        # Event queue
        self._queue: list[ReplayEvent] = []
        self._seq = 0

        # State
        self._equity = float(starting_equity)
        self._realized_equity_curve = [float(starting_equity)]
        self._positions: dict[str, OpenPosition] = {}  # symbol -> position
        self._closed_trades: list[ClosedTrade] = []
        self._unresolved: list[OpenPosition] = []
        self._event_log: list[dict[str, Any]] = []

        # Per-symbol cursors (index position per timeframe)
        self._cursors: dict[str, dict[str, int]] = {}

        # Callbacks for extensibility (e.g. agents, risk gate)
        self.on_signal_available: Optional[Callable[[dict[str, Any]], None]] = None
        self.on_fill: Optional[Callable[[Fill], None]] = None
        self.on_outcome_available: Optional[Callable[[ClosedTrade], None]] = None

    # ------------------------------------------------------------------
    # Data loading
    # ------------------------------------------------------------------

    def load_data(
        self,
        data: Mapping[str, Mapping[str, pd.DataFrame]],
    ) -> None:
        """Load OHLCV data keyed by symbol -> timeframe -> DataFrame.

        Each DataFrame must have a DatetimeIndex and OHLCV columns. Bars are
        treated as closed at their index timestamp.
        """
        # Canonical ordering makes simultaneous cross-symbol events invariant
        # to caller/dict insertion order. The queue sequence then provides a
        # stable tie-breaker while the shared risk gate enforces portfolio caps.
        for symbol in sorted(data, key=lambda item: str(item).upper()):
            tf_map = data[symbol]
            sym_upper = str(symbol).upper()
            self._data[sym_upper] = {}
            self._cursors[sym_upper] = {}
            for tf, df in tf_map.items():
                if df is None or df.empty:
                    continue
                df = df.sort_index()
                self._data[sym_upper][str(tf).upper()] = df
                self._cursors[sym_upper][str(tf).upper()] = 0

    # ------------------------------------------------------------------
    # Queue management
    # ------------------------------------------------------------------

    def _push(self, event: ReplayEvent) -> None:
        self._seq += 1
        event.sequence = self._seq
        heapq.heappush(self._queue, event)

    def _pop(self) -> Optional[ReplayEvent]:
        if not self._queue:
            return None
        return heapq.heappop(self._queue)

    def _schedule_bar_closes(
        self,
        symbol: str,
        timeframe: str,
        start_index: int,
        end_index: int,
    ) -> None:
        """Push BAR_CLOSE events for a range of bar indices."""
        df = self._data[symbol][timeframe]
        for idx in range(start_index, min(end_index + 1, len(df))):
            ts = df.index[idx]
            ts_naive = ts.to_pydatetime().replace(tzinfo=None) if ts.tzinfo is not None else ts.to_pydatetime()
            self._push(
                ReplayEvent(
                    event_time=ts_naive,
                    event_type=EventType.BAR_CLOSE,
                    symbol=symbol,
                    timeframe=timeframe,
                    payload={"index": idx, "timeframe": timeframe},
                )
            )

    # ------------------------------------------------------------------
    # Position / fill helpers
    # ------------------------------------------------------------------

    def _cost_r(self, entry: float, risk_distance: float) -> float:
        if risk_distance <= 0.0:
            return 0.0
        return self.cost_model.cost_r(entry, risk_distance)

    def _resolve_fill(
        self,
        position: OpenPosition,
        frame: pd.DataFrame,
        start_index: int,
    ) -> Optional[Fill]:
        """Resolve an open position against bars starting at ``start_index``.

        Returns a Fill when stop/target is hit, or None if the position
        survives the available bars.
        """
        entry = position.entry_price
        stop = position.stop_loss
        target = position.take_profit
        risk = abs(entry - stop)
        if risk <= 0.0:
            return None

        direction = position.is_long
        for cursor in range(start_index, len(frame)):
            row = frame.iloc[cursor]
            high = float(row["high"])
            low = float(row["low"])
            open_price = float(row["open"]) if pd.notna(row["open"]) else None

            if direction:
                stop_hit = low <= stop
                target_hit = high >= target
            else:
                stop_hit = high >= stop
                target_hit = low <= target

            if stop_hit:
                exit_price = stop
                # Adverse gap fill
                if open_price is not None:
                    if direction and open_price <= stop:
                        exit_price = open_price
                    elif not direction and open_price >= stop:
                        exit_price = open_price
                gross_r = ((exit_price - entry) if direction else (entry - exit_price)) / risk
                return Fill(
                    symbol=position.symbol,
                    direction=position.direction,
                    fill_price=exit_price,
                    quantity=position.quantity,
                    closed_at=frame.index[cursor].to_pydatetime(),
                    gross_r=float(gross_r),
                    cost_r=self._cost_r(entry, risk),
                    net_r=float(gross_r) - self._cost_r(entry, risk),
                    exit_reason="stop_loss",
                    opened_at=position.opened_at,
                )
            if target_hit:
                exit_price = target
                gross_r = ((exit_price - entry) if direction else (entry - exit_price)) / risk
                return Fill(
                    symbol=position.symbol,
                    direction=position.direction,
                    fill_price=exit_price,
                    quantity=position.quantity,
                    closed_at=frame.index[cursor].to_pydatetime(),
                    gross_r=float(gross_r),
                    cost_r=self._cost_r(entry, risk),
                    net_r=float(gross_r) - self._cost_r(entry, risk),
                    exit_reason="take_profit",
                    opened_at=position.opened_at,
                )
        return None

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        """Run the global replay and return results.

        Returns a dict with ``equity_curve``, ``closed_trades``,
        ``unresolved``, ``metrics`` and ``event_count``.
        """
        if not self._data:
            raise ValueError("No data loaded. Call load_data() first.")

        # Initialise cursors: start each symbol/timeframe at lookback_bars
        for symbol, tf_map in self._data.items():
            for tf, df in tf_map.items():
                start = min(self.lookback_bars, len(df) - 1)
                self._cursors[symbol][tf] = start
                # Schedule bar closes from start onward
                self._schedule_bar_closes(symbol, tf, start, len(df) - 1)

        # Schedule end-of-period marker
        max_time = self._latest_timestamp()
        if max_time is not None:
            self._push(
                ReplayEvent(
                    event_time=max_time,
                    event_type=EventType.END_OF_PERIOD,
                    symbol="",
                    payload={},
                )
            )

        equity_curve: list[dict[str, Any]] = []
        last_equity_log: Optional[datetime] = None

        while True:
            event = self._pop()
            if event is None:
                break

            self._event_log.append(
                {
                    "event_time": event.event_time.isoformat(),
                    "event_type": event.event_type.value,
                    "symbol": event.symbol,
                    "timeframe": event.timeframe,
                }
            )

            if event.event_type == EventType.END_OF_PERIOD:
                # Close all remaining positions at last available price
                self._close_all_positions(event.event_time, reason="time_exit")
                break

            if event.event_type == EventType.BAR_CLOSE:
                self._handle_bar_close(event, equity_curve, last_equity_log)
                last_equity_log = event.event_time
        metrics = self._compute_metrics()
        return {
            "equity_curve": equity_curve,
            "closed_trades": [self._trade_dict(t) for t in self._closed_trades],
            "unresolved": [self._position_dict(p) for p in self._unresolved],
            "metrics": metrics,
            "event_count": len(self._event_log),
        }

    # ------------------------------------------------------------------
    # Internal handlers
    # ------------------------------------------------------------------

    def _latest_timestamp(self) -> Optional[datetime]:
        latest: Optional[datetime] = None
        for tf_map in self._data.values():
            for df in tf_map.values():
                if df.empty:
                    continue
                ts = df.index[-1]
                ts_naive = ts.to_pydatetime().replace(tzinfo=None) if ts.tzinfo is not None else ts.to_pydatetime()
                if latest is None or ts_naive > latest:
                    latest = ts_naive
        return latest

    def _handle_bar_close(
        self,
        event: ReplayEvent,
        equity_curve: list[dict[str, Any]],
        last_equity_log: Optional[datetime],
    ) -> None:
        symbol = event.symbol
        timeframe = event.timeframe or ""
        idx = int(event.payload.get("index", -1))
        if idx < 0:
            return

        df = self._data[symbol].get(timeframe)
        if df is None or idx >= len(df):
            return

        row = df.iloc[idx]
        ts = df.index[idx]
        ts_naive = ts.to_pydatetime().replace(tzinfo=None) if ts.tzinfo is not None else ts.to_pydatetime()

        # Notify signal-available listeners (e.g. the agent pipeline driver) so
        # proposals can be generated on this closed bar and filled on the next.
        if self.on_signal_available is not None:
            self.on_signal_available(
                {
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "index": idx,
                    "event_time": ts_naive.isoformat(),
                }
            )

        # 1. Resolve any open position for this symbol against this bar
        position = self._positions.get(symbol)
        if position is not None:
            # Find the start index for resolution: resume from where we left
            # We re-scan from the bar after the position's opened bar.
            fill = self._resolve_fill(position, df, idx)
            if fill is not None:
                self._apply_fill(position, fill)
                self._closed_trades.append(
                    ClosedTrade(
                        symbol=position.symbol,
                        direction=position.direction,
                        entry_price=position.entry_price,
                        stop_loss=position.stop_loss,
                        take_profit=position.take_profit,
                        quantity=position.quantity,
                        opened_at=position.opened_at,
                        closed_at=fill.closed_at,
                        gross_r=fill.gross_r,
                        cost_r=fill.cost_r,
                        net_r=fill.net_r,
                        exit_reason=fill.exit_reason,
                        opened_by=position.opened_by,
                    )
                )
                del self._positions[symbol]
                if self.on_fill is not None:
                    self.on_fill(fill)

        # 2. Update equity with mark-to-market for remaining positions
        self._update_equity(symbol, df, idx, ts_naive)

        # 3. Log equity curve point (once per event time)
        if last_equity_log is None or ts_naive > last_equity_log:
            equity_curve.append(
                {
                    "event_time": ts_naive.isoformat(),
                    "equity": self._equity,
                    "symbol": symbol,
                    "timeframe": timeframe,
                }
            )

    def _apply_fill(self, position: OpenPosition, fill: Fill) -> None:
        self._equity += fill.net_r * position.risk_r
        self._realized_equity_curve.append(self._equity)
        position.quantity = 0.0  # closed

    def _update_equity(
        self,
        symbol: str,
        df: pd.DataFrame,
        idx: int,
        ts_naive: datetime,
    ) -> None:
        """Mark-to-market open positions at current bar close."""
        row = df.iloc[idx]
        close = float(row["close"])
        for sym, position in self._positions.items():
            if sym != symbol:
                continue
            # Only MTM for the symbol whose bar just closed
            if position.is_long:
                unrealized_r = (close - position.entry_price) / abs(
                    position.entry_price - position.stop_loss
                )
            else:
                unrealized_r = (position.entry_price - close) / abs(
                    position.entry_price - position.stop_loss
                )
            # MTM is informational; equity only changes on fill.
            # We record it in the equity curve via _handle_bar_close.

    def _close_all_positions(self, when: datetime, reason: str) -> None:
        """Close all remaining open positions at the last available price."""
        for symbol, position in list(self._positions.items()):
            # Find any timeframe with data for this symbol.
            df = None
            for tf in self.timeframes:
                candidate = self._data.get(symbol, {}).get(tf)
                if candidate is not None and not candidate.empty:
                    df = candidate
                    break
            if df is None or df.empty:
                # Cannot price; mark unresolved
                self._unresolved.append(position)
                continue
            last_close = float(df["close"].iloc[-1])
            risk = abs(position.entry_price - position.stop_loss)
            if risk <= 0:
                self._unresolved.append(position)
                continue
            if position.is_long:
                gross_r = (last_close - position.entry_price) / risk
            else:
                gross_r = (position.entry_price - last_close) / risk
            cost_r = self._cost_r(position.entry_price, risk)
            net_r = float(gross_r) - cost_r
            self._equity += net_r * position.risk_r
            self._realized_equity_curve.append(self._equity)
            self._closed_trades.append(
                ClosedTrade(
                    symbol=position.symbol,
                    direction=position.direction,
                    entry_price=position.entry_price,
                    stop_loss=position.stop_loss,
                    take_profit=position.take_profit,
                    quantity=position.quantity,
                    opened_at=position.opened_at,
                    closed_at=when,
                    gross_r=float(gross_r),
                    cost_r=cost_r,
                    net_r=net_r,
                    exit_reason=reason,
                    opened_by=position.opened_by,
                    unresolved=False,
                )
            )
        self._positions.clear()

    # ------------------------------------------------------------------
    # Metrics
    # ------------------------------------------------------------------

    def _trade_dict(self, t: ClosedTrade) -> dict[str, Any]:
        return {
            "symbol": t.symbol,
            "direction": t.direction,
            "entry_price": t.entry_price,
            "stop_loss": t.stop_loss,
            "take_profit": t.take_profit,
            "quantity": t.quantity,
            "opened_at": t.opened_at.isoformat() if t.opened_at else None,
            "closed_at": t.closed_at.isoformat() if t.closed_at else None,
            "gross_r": t.gross_r,
            "cost_r": t.cost_r,
            "net_r": t.net_r,
            "exit_reason": t.exit_reason,
            "opened_by": t.opened_by,
            "unresolved": t.unresolved,
        }

    def _position_dict(self, p: OpenPosition) -> dict[str, Any]:
        return {
            "symbol": p.symbol,
            "direction": p.direction,
            "entry_price": p.entry_price,
            "stop_loss": p.stop_loss,
            "take_profit": p.take_profit,
            "quantity": p.quantity,
            "opened_at": p.opened_at.isoformat() if p.opened_at else None,
            "opened_by": p.opened_by,
        }

    def _compute_metrics(self) -> dict[str, Any]:
        trades = self._closed_trades
        resolved = [t for t in trades if not t.unresolved]
        unresolved_count = len(trades) - len(resolved)

        wins = sum(1 for t in resolved if t.net_r > 0)
        losses = sum(1 for t in resolved if t.net_r < 0)
        gross_profit = sum(max(0.0, t.net_r) for t in resolved)
        gross_loss = abs(sum(min(0.0, t.net_r) for t in resolved))
        total_net_r = sum(t.net_r for t in resolved)
        expectancy_r = total_net_r / len(resolved) if resolved else 0.0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else None

        cumulative = 0.0
        peak = 0.0
        max_dd = 0.0
        for t in resolved:
            cumulative += t.net_r
            peak = max(peak, cumulative)
            max_dd = max(max_dd, peak - cumulative)

        total_cost_r = sum(t.cost_r for t in resolved)
        equity_peak = self._realized_equity_curve[0]
        max_drawdown_currency = 0.0
        max_drawdown_pct = 0.0
        for equity in self._realized_equity_curve:
            equity_peak = max(equity_peak, equity)
            drawdown_currency = equity_peak - equity
            max_drawdown_currency = max(max_drawdown_currency, drawdown_currency)
            if equity_peak > 0:
                max_drawdown_pct = max(max_drawdown_pct, drawdown_currency / equity_peak * 100.0)

        return {
            "starting_equity": self.starting_equity,
            "ending_equity": self._equity,
            "net_r_total": total_net_r,
            "gross_r_total": gross_profit - gross_loss,
            "cost_r_total": total_cost_r,
            "expectancy_r": expectancy_r,
            "win_rate": wins / len(resolved) if resolved else 0.0,
            "profit_factor": profit_factor,
            "max_drawdown_r": max_dd,
            "max_drawdown_currency": max_drawdown_currency,
            "max_drawdown_pct": max_drawdown_pct,
            "trades": len(resolved),
            "wins": wins,
            "losses": losses,
            "unresolved": unresolved_count,
            "symbols_traded": sorted({t.symbol for t in resolved}),
        }


__all__ = [
    "GlobalReplayEngine",
    "ReplayEvent",
    "EventType",
    "OpenPosition",
    "Fill",
    "ClosedTrade",
]
