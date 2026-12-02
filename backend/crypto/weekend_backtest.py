"""Research-only replay of the Reddit Weekend ETH strategy on Binance Spot."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from backend.crypto.backtest import STARTING_EQUITY, _buy_and_hold
from backend.crypto.risk import CryptoRiskManager, SymbolRules

PLAYBOOK_ID = "reddit_weekend_eth_v1"
EMA_FAST_PERIOD = 21
EMA_SLOW_PERIOD = 55
RSI_PERIOD = 14
STOP_LOSS_PCT = Decimal("0.045")
TAKE_PROFIT_PCT = Decimal("0.075")
MAX_HOLD_SECONDS = 172_800
WEEKLY_COOLDOWN_BARS = 12
_REPLAY_RULES = SymbolRules(Decimal(0), Decimal("0.00000001"), Decimal(0))


def _ema(values: list[Decimal], period: int) -> Decimal | None:
    if len(values) < period:
        return None
    multiplier = Decimal(2) / Decimal(period + 1)
    value = sum(values[:period], Decimal(0)) / Decimal(period)
    for item in values[period:]:
        value = item * multiplier + value * (Decimal(1) - multiplier)
    return value


def _rsi(values: list[Decimal], period: int = RSI_PERIOD) -> Decimal | None:
    if len(values) < period + 1:
        return None
    changes = [values[index] - values[index - 1] for index in range(1, len(values))]
    recent = changes[-period:]
    average_gain = sum((max(change, Decimal(0)) for change in recent), Decimal(0)) / Decimal(period)
    average_loss = sum((max(-change, Decimal(0)) for change in recent), Decimal(0)) / Decimal(period)
    if average_loss == 0:
        return Decimal(100)
    relative_strength = average_gain / average_loss
    return Decimal(100) - Decimal(100) / (Decimal(1) + relative_strength)


def weekend_eth_decision(
    bars: list[dict[str, Any]],
    *,
    symbol: str = "ETHUSDT",
    position: dict[str, Any] | None = None,
    traded_week: tuple[int, int] | None = None,
    regime: str = "NORMAL",
    crisis_score: float = 0.0,
) -> dict[str, Any]:
    """Return the source playbook's close-of-bar decision, using UTC bar opens."""
    if not bars:
        return {"action": "observe", "reason": "no_closed_bars"}
    last = bars[-1]
    timestamp = datetime.fromtimestamp(int(last["open_ms"]) / 1000, UTC)
    week = (timestamp.isocalendar().year, timestamp.isocalendar().week)
    weekday, hour = timestamp.weekday(), timestamp.hour
    if (position is None and (weekday != 4 or not 17 <= hour <= 23 or week == traded_week)):
        return {"action": "hold_flat", "reason": "outside_weekly_entry_window"}
    closes = [bar["close"] for bar in bars[-(EMA_SLOW_PERIOD + 10):]]
    fast = _ema(closes, EMA_FAST_PERIOD)
    slow = _ema(closes, EMA_SLOW_PERIOD)
    rsi = _rsi(closes)
    if fast is None or slow is None or rsi is None:
        return {"action": "observe", "reason": "insufficient_warmup"}

    if position is not None:
        scheduled_exit = (weekday == 6 and hour >= 20) or (weekday == 0 and hour <= 3)
        weekend_overbought = rsi > Decimal(76) and weekday in (5, 6)
        if scheduled_exit or weekend_overbought:
            reason = "weekend_session_end" if scheduled_exit else "weekend_rsi_overbought_tp"
            return {"action": "exit_long", "reason": reason, "decision_ms": last["available_ms"]}
        return {"action": "hold_long", "reason": "weekend_position_open"}

    if regime in {"CRISIS", "MELTDOWN"} or crisis_score > 0.65:
        return {"action": "hold_flat", "reason": "market_crisis_filter"}
    if last["close"] < slow * Decimal("0.985"):
        return {"action": "hold_flat", "reason": "below_slow_ema_filter"}
    if not Decimal(38) <= rsi <= Decimal(72):
        return {"action": "hold_flat", "reason": "rsi_outside_entry_band"}

    return {
        "action": "enter_long",
        "reason": "friday_weekend_seasonality_entry",
        "setup_id": f"{PLAYBOOK_ID}:{symbol.upper()}:{last['available_ms']}",
        "decision_ms": last["available_ms"],
        "week": week,
        "stop_loss_pct": str(STOP_LOSS_PCT),
        "take_profit_pct": str(TAKE_PROFIT_PCT),
    }


def _simulate_weekend(
    bars: list[dict[str, Any]], *, segment_start: int, segment_end: int,
    symbol: str, starting_equity: Decimal, rules: SymbolRules,
    fee_bps_per_side: Decimal, slippage_bps_per_side: Decimal,
    max_drawdown_pct: Decimal,
) -> dict[str, Any]:
    risk = CryptoRiskManager(stop_loss_pct=STOP_LOSS_PCT,
                             fee_bps_per_side=fee_bps_per_side,
                             slippage_bps_per_side=slippage_bps_per_side,
                             max_drawdown_pct=max_drawdown_pct)
    cash = Decimal(starting_equity)
    peak_equity = cash
    position: dict[str, Any] | None = None
    pending: dict[str, Any] | None = None
    traded_week: tuple[int, int] | None = None
    last_exit_index = -10_000
    fees_paid = Decimal(0)
    slippage_paid = Decimal(0)
    trades: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    equity_curve = [cash]
    max_intrabar_drawdown = Decimal(0)
    exit_reasons: dict[str, int] = {}
    drawdown_breached = False

    for index in range(segment_start, segment_end):
        bar = bars[index]
        closed_at_open = False

        if pending and pending["action"] == "enter_long" and position is None:
            decision = risk.check_entry(cash=cash, equity=cash, peak_equity=peak_equity,
                                        price=bar["open"], rules=rules, has_position=False,
                                        kill_switch=drawdown_breached)
            if decision.accepted:
                entry_equity = cash
                fill_price = bar["open"] * (Decimal(1) + risk.slippage_rate)
                fee = decision.quantity * fill_price * risk.fee_rate
                cash -= decision.quantity * fill_price + fee
                fees_paid += fee
                slippage_paid += decision.quantity * bar["open"] * risk.slippage_rate
                position = {
                    "quantity": decision.quantity,
                    "entry_price": fill_price,
                    "stop_price": fill_price * (Decimal(1) - STOP_LOSS_PCT),
                    "take_profit_price": fill_price * (Decimal(1) + TAKE_PROFIT_PCT),
                    "opened_ms": bar["open_ms"],
                    "entry_equity": entry_equity,
                    "setup_id": pending["setup_id"],
                }
            else:
                rejections.append({"event_ms": bar["open_ms"], "reason": decision.reason})
            pending = None

        elif pending and pending["action"] == "exit_long" and position is not None:
            raw_exit = bar["open"]
            self_close = _close_position(position, raw_exit, risk, cash, fees_paid, slippage_paid,
                                         trades, exit_reasons, pending["reason"], bar["open_ms"])
            cash, fees_paid, slippage_paid = self_close
            position = None
            pending = None
            last_exit_index = index
            closed_at_open = True

        if position is not None and not closed_at_open:
            raw_exit, exit_reason = _intrabar_exit(bar, position)
            if raw_exit is not None:
                cash, fees_paid, slippage_paid = _close_position(
                    position, raw_exit, risk, cash, fees_paid, slippage_paid, trades,
                    exit_reasons, exit_reason, bar["available_ms"],
                )
                position = None
                last_exit_index = index
                closed_at_open = True

        if position is not None:
            liquidation_value = (position["quantity"] * bar["low"]
                                * (Decimal(1) - risk.slippage_rate)
                                * (Decimal(1) - risk.fee_rate))
            adverse_equity = cash + liquidation_value
            if peak_equity > 0:
                bar_drawdown = max(Decimal(0), (peak_equity - adverse_equity) / peak_equity)
                max_intrabar_drawdown = max(max_intrabar_drawdown, bar_drawdown)
                if bar_drawdown >= max_drawdown_pct:
                    drawdown_breached = True
                    pending = {"action": "exit_long", "reason": "max_drawdown_guard"}

        if position is None and peak_equity > 0:
            realized_drawdown = (peak_equity - cash) / peak_equity
            if realized_drawdown >= max_drawdown_pct:
                drawdown_breached = True

        if position is not None:
            held_seconds = (int(bar["available_ms"]) - int(position["opened_ms"])) / 1000
            if held_seconds >= MAX_HOLD_SECONDS:
                pending = {"action": "exit_long", "reason": "time_expiry"}
            else:
                history = bars[max(0, index - EMA_SLOW_PERIOD - 9):index + 1]
                decision = weekend_eth_decision(history, symbol=symbol, position=position,
                                                traded_week=traded_week)
                if decision["action"] == "exit_long":
                    pending = decision
        elif (not closed_at_open and not drawdown_breached
              and index - last_exit_index >= WEEKLY_COOLDOWN_BARS):
            history = bars[max(0, index - EMA_SLOW_PERIOD - 9):index + 1]
            decision = weekend_eth_decision(history, symbol=symbol, traded_week=traded_week)
            if decision["action"] == "enter_long":
                traded_week = decision["week"]
                pending = decision

        equity = cash + (position["quantity"] * bar["close"] if position else Decimal(0))
        peak_equity = max(peak_equity, equity)
        equity_curve.append(equity)

    ending_equity = cash + (position["quantity"] * bars[segment_end - 1]["close"] if position else Decimal(0))
    maximum_drawdown = Decimal(0)
    peak = equity_curve[0]
    for equity in equity_curve:
        peak = max(peak, equity)
        if peak > 0:
            maximum_drawdown = max(maximum_drawdown, (peak - equity) / peak)
    return {
        "starting_equity": str(starting_equity), "ending_equity": str(ending_equity),
        "net_return_pct": str((ending_equity / starting_equity - 1) * 100),
        "max_drawdown_pct": str(maximum_drawdown * 100),
        "max_intrabar_drawdown_pct": str(max_intrabar_drawdown * 100),
        "closed_trades": len(trades),
        "drawdown_guard_tripped": drawdown_breached,
        "win_rate_pct": str(Decimal(sum(trade["net_return"] > 0 for trade in trades))
                             / Decimal(max(1, len(trades))) * 100),
        "estimated_fees_usd": str(fees_paid), "estimated_slippage_usd": str(slippage_paid),
        "fees_and_slippage_bps_per_side": str(fee_bps_per_side + slippage_bps_per_side),
        "open_position": position is not None,
        "trade_times": [{key: value for key, value in trade.items() if key != "net_return"}
                        for trade in trades],
        "trade_net_returns": [float(trade["net_return"]) for trade in trades],
        "rejections": rejections, "exit_reasons": exit_reasons,
    }


def _intrabar_exit(bar: dict[str, Any], position: dict[str, Any]) -> tuple[Decimal | None, str]:
    """Resolve OHLC stop/target collisions conservatively (stop wins if both hit)."""
    opening = bar["open"]
    stop = position["stop_price"]
    target = position["take_profit_price"]
    if opening <= stop:
        return opening, "stop_loss_gap"
    if opening >= target:
        return target, "take_profit"
    stop_hit = bar["low"] <= stop
    target_hit = bar["high"] >= target
    if stop_hit:
        return stop, "stop_loss"
    if target_hit:
        return target, "take_profit"
    return None, ""


def _close_position(
    position: dict[str, Any], raw_exit: Decimal, risk: CryptoRiskManager, cash: Decimal,
    fees_paid: Decimal, slippage_paid: Decimal, trades: list[dict[str, Any]],
    exit_reasons: dict[str, int], reason: str, closed_ms: int,
) -> tuple[Decimal, Decimal, Decimal]:
    quantity = position["quantity"]
    fill_price = raw_exit * (Decimal(1) - risk.slippage_rate)
    fee = quantity * fill_price * risk.fee_rate
    cash += quantity * fill_price - fee
    fees_paid += fee
    slippage_paid += quantity * raw_exit * risk.slippage_rate
    trades.append({"opened_at_ms": position["opened_ms"], "closed_at_ms": closed_ms,
                   "net_return": cash / position["entry_equity"] - 1})
    exit_reasons[reason] = exit_reasons.get(reason, 0) + 1
    return cash, fees_paid, slippage_paid


def run_weekend_eth_backtest(
    bars: list[dict[str, Any]], *, symbol: str, data_hash: str, rules: SymbolRules | None = None,
    interval: str = "1h", fee_bps_per_side: Decimal = Decimal("10"),
    slippage_bps_per_side: Decimal = Decimal("5"),
    max_drawdown_pct: Decimal = Decimal("0.20"),
    include_wallet_scenarios: bool = True,
) -> dict[str, Any]:
    """Run chronological 60/20/20 research replay; not wired to the public API."""
    if len(bars) < 200:
        raise ValueError("At least 200 closed bars are required for chronological splits.")
    if any(bars[i]["open_ms"] >= bars[i + 1]["open_ms"] for i in range(len(bars) - 1)):
        raise ValueError("Historical bars must be strictly chronological.")
    interval_ms = {"5m": 300_000, "1h": 3_600_000}.get(interval)
    if interval_ms is None:
        raise ValueError("Only 5m and 1h replay intervals are supported.")
    if any(bars[i + 1]["open_ms"] - bars[i]["open_ms"] != interval_ms
           for i in range(len(bars) - 1)):
        raise ValueError("Historical bars contain a gap; no candles are synthesized.")

    n = len(bars)
    first, second = int(n * 0.6), int(n * 0.8)
    windows = (("design", 0, first), ("validation", first, second), ("holdout", second, n))
    effective_rules = rules or _REPLAY_RULES
    result: dict[str, Any] = {
        "symbol": symbol, "playbook": PLAYBOOK_ID, "source": "Reddit/GitHub CacheCarti/Crypto-Strategies",
        "timeframe": interval, "data_hash": data_hash, "bar_count": n,
        "split": {"design": "60%", "validation": "20%", "holdout": "20%"},
        "research_only": True,
        "source_assumptions": {
            "market_regime": "NORMAL", "crisis_score": 0.0,
            "reason": "Source code defaults to these values when no market context is supplied.",
        },
        "adaptations": [
            "Source domain ETH/USDC mapped to available ETH/USDT market data.",
            f"Source report is approximately six months at 5-minute resolution; replay uses {interval} candles.",
            f"Fee and slippage assumptions are {fee_bps_per_side}/{slippage_bps_per_side} bps per side "
            f"({2 * (fee_bps_per_side + slippage_bps_per_side)} bps round trip).",
            "The source market-regime/crisis series is unavailable; source-code defaults NORMAL/0.0 are used.",
            "Current Binance lot rules proxy for historical rules; stop/target use candle OHLC, with stop first "
            "if both touch in one candle.",
            "Open positions are marked at the final close without forced liquidation or exit cost.",
            f"A {max_drawdown_pct * 100}% portfolio drawdown triggers next-bar-open liquidation and blocks "
            "further entries for that chronological window; gaps can still exceed the threshold.",
        ],
        "lot_rules": {"min_qty": str(effective_rules.min_qty), "step_size": str(effective_rules.step_size),
                      "min_notional": str(effective_rules.min_notional),
                      "basis": "current_exchange_rules" if rules is not None else "permissive_fixture_default"},
        "windows": {},
        "risk_parameters": {
            "max_drawdown_pct": str(max_drawdown_pct * 100),
            "fee_bps_per_side": str(fee_bps_per_side),
            "slippage_bps_per_side": str(slippage_bps_per_side),
        },
    }
    for name, start, end in windows:
        strategy = _simulate_weekend(bars, segment_start=start, segment_end=end, symbol=symbol,
                                     starting_equity=STARTING_EQUITY, rules=effective_rules,
                                     fee_bps_per_side=fee_bps_per_side,
                                     slippage_bps_per_side=slippage_bps_per_side,
                                     max_drawdown_pct=max_drawdown_pct)
        baseline = _buy_and_hold(
            bars, start, end, starting_cash=STARTING_EQUITY, rules=effective_rules,
            fee_bps_per_side=fee_bps_per_side,
            slippage_bps_per_side=slippage_bps_per_side,
        )
        wallets = {}
        for amount in (Decimal(1), Decimal(5), Decimal(10)) if include_wallet_scenarios else ():
            wallets[str(amount)] = _simulate_weekend(
                bars, segment_start=start, segment_end=end, symbol=symbol,
                starting_equity=amount, rules=effective_rules,
                fee_bps_per_side=fee_bps_per_side,
                slippage_bps_per_side=slippage_bps_per_side,
                max_drawdown_pct=max_drawdown_pct,
            )
        strategy.pop("equity_curve", None)
        strategy.pop("bar_returns", None)
        result["windows"][name] = {
            "start_utc": datetime.fromtimestamp(bars[start]["open_ms"] / 1000, UTC).isoformat(),
            "end_utc": datetime.fromtimestamp(bars[end - 1]["available_ms"] / 1000, UTC).isoformat(),
            "strategy": strategy, "buy_and_hold": baseline, "wallet_scenarios": wallets,
        }
    return result


def run_weekend_rolling_windows(
    bars: list[dict[str, Any]], *, symbol: str, rules: SymbolRules,
    interval: str = "5m", window_days: int = 90,
    fee_bps_per_side: Decimal = Decimal("10"),
    slippage_bps_per_side: Decimal = Decimal("5"),
    max_drawdown_pct: Decimal = Decimal("0.20"),
) -> list[dict[str, Any]]:
    """Evaluate the frozen playbook in consecutive flat-start calendar windows."""
    interval_ms = {"5m": 300_000, "1h": 3_600_000}.get(interval)
    if interval_ms is None or window_days < 30:
        raise ValueError("Use 5m/1h candles and rolling windows of at least 30 days.")
    window_bars = window_days * 86_400_000 // interval_ms
    minimum_bars = 30 * 86_400_000 // interval_ms
    if any(bars[i + 1]["open_ms"] - bars[i]["open_ms"] != interval_ms
           for i in range(len(bars) - 1)):
        raise ValueError("Historical bars contain a gap; no candles are synthesized.")

    output = []
    effective_rules = rules
    start = 0
    while start < len(bars):
        end = min(start + window_bars, len(bars))
        if end - start < minimum_bars:
            break
        strategy = _simulate_weekend(
            bars, segment_start=start, segment_end=end, symbol=symbol,
            starting_equity=STARTING_EQUITY, rules=effective_rules,
            fee_bps_per_side=fee_bps_per_side,
            slippage_bps_per_side=slippage_bps_per_side,
            max_drawdown_pct=max_drawdown_pct,
        )
        baseline = _buy_and_hold(
            bars, start, end, starting_cash=STARTING_EQUITY, rules=effective_rules,
            fee_bps_per_side=fee_bps_per_side,
            slippage_bps_per_side=slippage_bps_per_side,
        )
        output.append({
            "start_utc": datetime.fromtimestamp(bars[start]["open_ms"] / 1000, UTC).isoformat(),
            "end_utc": datetime.fromtimestamp(bars[end - 1]["available_ms"] / 1000, UTC).isoformat(),
            "strategy": strategy, "buy_and_hold": baseline,
        })
        start = end
    return output
