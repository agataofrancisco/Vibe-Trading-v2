"""Research-only Bitcoin Spot trading-range breakout replay."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from math import sqrt
from statistics import stdev
from typing import Any, Callable

from backend.crypto.backtest import STARTING_EQUITY, _buy_and_hold
from backend.crypto.risk import CryptoRiskManager, SymbolRules

PLAYBOOK_ID = "btc_trading_range_breakout_spot_v1"
LOOKBACKS = (50, 150, 200)
MAX_DRAWDOWN_PCT = Decimal("0.20")
_REPLAY_RULES = SymbolRules(Decimal(0), Decimal("0.00000001"), Decimal(0))


def breakout_decision(
    bars: list[dict[str, Any]], *, lookback: int, position_open: bool,
) -> dict[str, Any]:
    """Signal on a daily close versus the prior N completed daily closes."""
    if len(bars) < lookback + 1:
        return {"action": "hold", "reason": "insufficient_warmup"}
    previous_closes = [bar["close"] for bar in bars[-lookback - 1:-1]]
    resistance = max(previous_closes)
    support = min(previous_closes)
    current = bars[-1]
    close = current["close"]
    if position_open and close < support:
        return {"action": "exit_long", "reason": "close_below_prior_range_low"}
    if not position_open and close > resistance:
        return {
            "action": "enter_long", "reason": "close_above_prior_range_high",
            "decision_ms": current["available_ms"],
        }
    return {"action": "hold", "reason": "inside_prior_range"}


def sma200_decision(
    bars: list[dict[str, Any]], *, lookback: int = 200, position_open: bool,
) -> dict[str, Any]:
    """Long/cash daily trend filter: close versus its 200-observation SMA."""
    if len(bars) < lookback:
        return {"action": "hold", "reason": "insufficient_warmup"}
    window = [bar["close"] for bar in bars[-lookback:]]
    average = sum(window, Decimal(0)) / Decimal(lookback)
    above_trend = bars[-1]["close"] > average
    if position_open and not above_trend:
        return {"action": "exit_long", "reason": "close_at_or_below_sma200"}
    if not position_open and above_trend:
        return {"action": "enter_long", "reason": "close_above_sma200",
                "decision_ms": bars[-1]["available_ms"]}
    return {"action": "hold", "reason": "sma200_state_unchanged"}


def time_series_momentum_decision(
    bars: list[dict[str, Any]], *, lookback: int = 365, position_open: bool,
) -> dict[str, Any]:
    """Long/cash daily time-series momentum: current close versus 365 bars ago."""
    if len(bars) < lookback + 1:
        return {"action": "hold", "reason": "insufficient_warmup"}
    is_positive = bars[-1]["close"] > bars[-lookback - 1]["close"]
    if position_open and not is_positive:
        return {"action": "exit_long", "reason": "trailing_365d_return_nonpositive"}
    if not position_open and is_positive:
        return {"action": "enter_long", "reason": "trailing_365d_return_positive",
                "decision_ms": bars[-1]["available_ms"]}
    return {"action": "hold", "reason": "time_series_momentum_state_unchanged"}


def _daily_gap_stats(bars: list[dict[str, Any]]) -> dict[str, int]:
    interval_ms = 86_400_000
    if any(bars[i]["open_ms"] >= bars[i + 1]["open_ms"] for i in range(len(bars) - 1)):
        raise ValueError("Daily bars must be strictly chronological.")
    if any(bar["open_ms"] % interval_ms != 0
           or bar["available_ms"] - bar["open_ms"] != interval_ms
           for bar in bars):
        raise ValueError("Each daily observation must be one complete UTC day.")
    gaps = [((bars[i + 1]["open_ms"] - bars[i]["open_ms"]) // interval_ms) - 1
            for i in range(len(bars) - 1)]
    if any(gap < 0 for gap in gaps):
        raise ValueError("Daily bars overlap or are out of order.")
    missing_days = [gap for gap in gaps if gap > 0]
    return {"gap_count": len(missing_days), "missing_days": sum(missing_days),
            "largest_gap_days": max(missing_days, default=0)}


def _close(
    position: dict[str, Any], raw_price: Decimal, risk: CryptoRiskManager,
    cash: Decimal, fees: Decimal, slippage: Decimal, trades: list[dict[str, Any]],
    reasons: dict[str, int], reason: str, closed_ms: int,
) -> tuple[Decimal, Decimal, Decimal]:
    qty = position["quantity"]
    fill = raw_price * (Decimal(1) - risk.slippage_rate)
    fee = qty * fill * risk.fee_rate
    cash += qty * fill - fee
    fees += fee
    slippage += qty * raw_price * risk.slippage_rate
    trades.append({"opened_at_ms": position["opened_ms"], "closed_at_ms": closed_ms,
                   "net_return": cash / position["entry_equity"] - 1})
    reasons[reason] = reasons.get(reason, 0) + 1
    return cash, fees, slippage


def _simulate(
    bars: list[dict[str, Any]], *, start: int, end: int, lookback: int,
    rules: SymbolRules, fee_bps_per_side: Decimal,
    slippage_bps_per_side: Decimal,
    max_drawdown_pct: Decimal = MAX_DRAWDOWN_PCT,
    decision_fn: Callable[..., dict[str, Any]] = breakout_decision,
) -> dict[str, Any]:
    risk = CryptoRiskManager(fee_bps_per_side=fee_bps_per_side,
                             slippage_bps_per_side=slippage_bps_per_side,
                             max_drawdown_pct=max_drawdown_pct)
    cash = STARTING_EQUITY
    peak = cash
    position: dict[str, Any] | None = None
    pending: dict[str, str] | None = None
    locked = False
    fees = Decimal(0)
    slippage = Decimal(0)
    equity_curve = [cash]
    max_intrabar_drawdown = Decimal(0)
    trades: list[dict[str, Any]] = []
    reasons: dict[str, int] = {}
    rejections: list[dict[str, Any]] = []

    for index in range(start, end):
        bar = bars[index]
        closed_at_open = False
        if pending and pending["action"] == "enter_long" and position is None:
            sizing = risk.check_entry(cash=cash, equity=cash, peak_equity=peak,
                                      price=bar["open"], rules=rules, has_position=False,
                                      kill_switch=locked)
            if sizing.accepted:
                entry_equity = cash
                fill = bar["open"] * (Decimal(1) + risk.slippage_rate)
                fee = sizing.quantity * fill * risk.fee_rate
                cash -= sizing.quantity * fill + fee
                fees += fee
                slippage += sizing.quantity * bar["open"] * risk.slippage_rate
                position = {"quantity": sizing.quantity, "opened_ms": bar["open_ms"],
                            "entry_equity": entry_equity}
            else:
                rejections.append({"event_ms": bar["open_ms"], "reason": sizing.reason})
            pending = None
        elif pending and pending["action"] == "exit_long" and position is not None:
            cash, fees, slippage = _close(
                position, bar["open"], risk, cash, fees, slippage, trades, reasons,
                pending["reason"], bar["open_ms"],
            )
            position = None
            pending = None
            closed_at_open = True

        if position is not None and not closed_at_open:
            liquidation_equity = (cash + position["quantity"] * bar["low"]
                                  * (Decimal(1) - risk.slippage_rate)
                                  * (Decimal(1) - risk.fee_rate))
            if peak > 0:
                intrabar_dd = max(Decimal(0), (peak - liquidation_equity) / peak)
                max_intrabar_drawdown = max(max_intrabar_drawdown, intrabar_dd)
                if intrabar_dd >= max_drawdown_pct:
                    locked = True
                    pending = {"action": "exit_long", "reason": "max_drawdown_guard"}

        if position is None and peak > 0 and (peak - cash) / peak >= max_drawdown_pct:
            locked = True

        if position is not None and not pending:
            history = bars[max(0, index - lookback):index + 1]
            decision = decision_fn(history, lookback=lookback, position_open=True)
            if decision["action"] == "exit_long":
                pending = decision
        elif position is None and not pending and not closed_at_open and not locked:
            history = bars[max(0, index - lookback):index + 1]
            decision = decision_fn(history, lookback=lookback, position_open=False)
            if decision["action"] == "enter_long":
                pending = decision

        equity = cash + (position["quantity"] * bar["close"] if position else Decimal(0))
        peak = max(peak, equity)
        equity_curve.append(equity)

    ending_equity = cash + (position["quantity"] * bars[end - 1]["close"] if position else Decimal(0))
    drawdown = Decimal(0)
    running_peak = equity_curve[0]
    for value in equity_curve:
        running_peak = max(running_peak, value)
        if running_peak > 0:
            drawdown = max(drawdown, (running_peak - value) / running_peak)
    daily_returns = [float(equity_curve[i] / equity_curve[i - 1] - 1)
                     for i in range(1, len(equity_curve)) if equity_curve[i - 1] != 0]
    sharpe = 0.0
    if len(daily_returns) > 1 and stdev(daily_returns) > 0:
        sharpe = sqrt(365) * (sum(daily_returns) / len(daily_returns)) / stdev(daily_returns)
    return {
        "starting_equity": str(STARTING_EQUITY), "ending_equity": str(ending_equity),
        "net_return_pct": str((ending_equity / STARTING_EQUITY - 1) * 100),
        "max_drawdown_pct": str(drawdown * 100),
        "max_intrabar_drawdown_pct": str(max_intrabar_drawdown * 100),
        "annualized_sharpe": sharpe,
        "closed_trades": len(trades),
        "win_rate_pct": str(Decimal(sum(t["net_return"] > 0 for t in trades))
                             / Decimal(max(1, len(trades))) * 100),
        "estimated_fees_usd": str(fees), "estimated_slippage_usd": str(slippage),
        "fees_and_slippage_bps_per_side": str(fee_bps_per_side + slippage_bps_per_side),
        "drawdown_guard_tripped": locked, "open_position": position is not None,
        "trade_times": [{key: value for key, value in trade.items() if key != "net_return"}
                        for trade in trades],
        "trade_net_returns": [float(trade["net_return"]) for trade in trades],
        "exit_reasons": reasons, "rejections": rejections,
    }


def run_long_cash_segment(
    bars: list[dict[str, Any]], *, symbol: str, start: int, end: int,
    lookback: int, decision_fn: Callable[..., dict[str, Any]],
    rules: SymbolRules, fee_bps_per_side: Decimal,
    slippage_bps_per_side: Decimal, max_drawdown_pct: Decimal = MAX_DRAWDOWN_PCT,
) -> dict[str, Any]:
    """Replay one frozen daily long/cash rule over a single window."""
    if start < 0 or end > len(bars) or start >= end:
        raise ValueError("Invalid daily replay segment.")
    gaps = _daily_gap_stats(bars[:end])
    strategy = _simulate(
        bars, start=start, end=end, lookback=lookback, rules=rules,
        fee_bps_per_side=fee_bps_per_side,
        slippage_bps_per_side=slippage_bps_per_side,
        max_drawdown_pct=max_drawdown_pct,
        decision_fn=decision_fn,
    )
    baseline = _buy_and_hold(
        bars, start, end, starting_cash=STARTING_EQUITY, rules=rules,
        fee_bps_per_side=fee_bps_per_side,
        slippage_bps_per_side=slippage_bps_per_side,
    )
    return {
        "symbol": symbol, "start_utc": datetime.fromtimestamp(bars[start]["open_ms"] / 1000, UTC).isoformat(),
        "end_utc": datetime.fromtimestamp(bars[end - 1]["available_ms"] / 1000, UTC).isoformat(),
        "source_gaps": gaps, "strategy": strategy, "buy_and_hold": baseline,
    }


def run_breakout_backtest(
    bars: list[dict[str, Any]], *, symbol: str, data_hash: str,
    rules: SymbolRules | None = None, lookbacks: tuple[int, ...] = LOOKBACKS,
    fee_bps_per_side: Decimal = Decimal("10"),
    slippage_bps_per_side: Decimal = Decimal("5"),
) -> dict[str, Any]:
    """Replay predeclared trading-range lookbacks on daily Spot bars."""
    if len(bars) < 400:
        raise ValueError("At least 400 completed daily bars are required.")
    gap_stats = _daily_gap_stats(bars)
    if any(value not in LOOKBACKS for value in lookbacks) or not lookbacks:
        raise ValueError("Only the predeclared 50/150/200-day lookbacks are allowed.")

    n = len(bars)
    boundaries = (0, int(n * 0.6), int(n * 0.8), n)
    segments = (("design", boundaries[0], boundaries[1]),
                ("validation", boundaries[1], boundaries[2]),
                ("holdout", boundaries[2], boundaries[3]))
    effective_rules = rules or _REPLAY_RULES
    result: dict[str, Any] = {
        "symbol": symbol, "playbook": PLAYBOOK_ID, "timeframe": "1d",
        "data_hash": data_hash, "bar_count": n, "research_only": True,
        "split": {"design": "60%", "validation": "20%", "holdout": "20%"},
        "parameters_predeclared": list(lookbacks),
        "source_gaps": gap_stats,
        "execution_model": "Daily close signal; next daily open fill; one long or flat; no leverage.",
        "risk_model": "95% max exposure; 20% intrabar drawdown exit at next open and window lock.",
        "cost_model": {"fee_bps_per_side": str(fee_bps_per_side),
                       "slippage_bps_per_side": str(slippage_bps_per_side)},
        "lot_rules": {"min_qty": str(effective_rules.min_qty), "step_size": str(effective_rules.step_size),
                      "min_notional": str(effective_rules.min_notional),
                      "basis": "current_exchange_rules" if rules is not None else "fixture_default"},
        "windows": {},
    }
    for role, start, end in segments:
        per_lookback = {}
        for lookback in lookbacks:
            strategy = _simulate(
                bars, start=start, end=end, lookback=lookback, rules=effective_rules,
                fee_bps_per_side=fee_bps_per_side,
                slippage_bps_per_side=slippage_bps_per_side,
            )
            per_lookback[str(lookback)] = strategy
        baseline = _buy_and_hold(
            bars, start, end, starting_cash=STARTING_EQUITY, rules=effective_rules,
            fee_bps_per_side=fee_bps_per_side,
            slippage_bps_per_side=slippage_bps_per_side,
        )
        result["windows"][role] = {
            "start_utc": datetime.fromtimestamp(bars[start]["open_ms"] / 1000, UTC).isoformat(),
            "end_utc": datetime.fromtimestamp(bars[end - 1]["available_ms"] / 1000, UTC).isoformat(),
            "strategies": per_lookback, "buy_and_hold": baseline,
        }
    return result


def run_breakout_rolling_windows(
    bars: list[dict[str, Any]], *, symbol: str, rules: SymbolRules,
    lookbacks: tuple[int, ...] = LOOKBACKS, window_days: int = 365,
    fee_bps_per_side: Decimal = Decimal("10"),
    slippage_bps_per_side: Decimal = Decimal("5"),
) -> list[dict[str, Any]]:
    """Run the frozen lookbacks in consecutive, flat-start annual windows."""
    if window_days < 180:
        raise ValueError("Rolling validation windows must be at least 180 days.")
    _daily_gap_stats(bars)
    window_bars = window_days
    minimum_bars = 180
    output = []
    for start in range(0, len(bars), window_bars):
        end = min(start + window_bars, len(bars))
        if end - start < minimum_bars:
            break
        strategies = {}
        for lookback in lookbacks:
            strategies[str(lookback)] = _simulate(
                bars, start=start, end=end, lookback=lookback, rules=rules,
                fee_bps_per_side=fee_bps_per_side,
                slippage_bps_per_side=slippage_bps_per_side,
            )
        baseline = _buy_and_hold(
            bars, start, end, starting_cash=STARTING_EQUITY, rules=rules,
            fee_bps_per_side=fee_bps_per_side,
            slippage_bps_per_side=slippage_bps_per_side,
        )
        output.append({
            "start_utc": datetime.fromtimestamp(bars[start]["open_ms"] / 1000, UTC).isoformat(),
            "end_utc": datetime.fromtimestamp(bars[end - 1]["available_ms"] / 1000, UTC).isoformat(),
            "strategies": strategies, "buy_and_hold": baseline,
        })
    return output
