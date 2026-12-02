"""Causal, close-bar replay for the Crypto Spot momentum v1 playbook."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from math import sqrt
from statistics import stdev
from typing import Any

from backend.crypto.risk import CryptoRiskManager, SymbolRules
from backend.crypto.strategies import PLAYBOOK_ID, WARMUP_BARS, spot_momentum_decision

STARTING_EQUITY = Decimal("10000")
_REPLAY_RULES = SymbolRules(min_qty=Decimal(0), step_size=Decimal("0.00000001"), min_notional=Decimal(0))


def _simulate(bars: list[dict[str, Any]], *, segment_start: int, segment_end: int,
              symbol: str = "BTCUSDT", starting_equity: Decimal = STARTING_EQUITY,
              rules: SymbolRules = _REPLAY_RULES) -> dict[str, Any]:
    """Replay the paper engine's decision transition and next-open fill sequence.

    When no filters are supplied (unit fixtures), permissive lot rules avoid
    assuming venue constraints. Production research supplies current rules as
    a proxy because point-in-time historical filters are unavailable.
    """
    risk = CryptoRiskManager()
    cash = Decimal(starting_equity)
    peak_equity = Decimal(starting_equity)
    position: dict[str, Any] | None = None
    pending: dict[str, Any] | None = None
    fees_paid = Decimal(0)
    slippage_paid = Decimal(0)
    trades: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    equity_curve = [cash]
    decision_trace: list[dict[str, Any]] = []

    if segment_start > 0:
        warmup = bars[max(0, segment_start - WARMUP_BARS - 1):segment_start]
        if warmup:
            prior = spot_momentum_decision(warmup, symbol=symbol)
            if prior["action"] == "enter_long":
                pending = prior

    for index in range(segment_start, segment_end):
        bar = bars[index]
        if pending:
            if pending["action"] == "enter_long" and position is None:
                decision = risk.check_entry(cash=cash, equity=cash, peak_equity=peak_equity,
                                            price=bar["open"], rules=rules,
                                            has_position=False)
                if decision.accepted:
                    equity_at_entry = cash
                    slippage = decision.quantity * bar["open"] * risk.slippage_rate
                    fill_price = bar["open"] + slippage / decision.quantity
                    fee = decision.quantity * fill_price * risk.fee_rate
                    cash -= decision.quantity * fill_price + fee
                    fees_paid += fee
                    slippage_paid += slippage
                    position = {
                        "quantity": decision.quantity,
                        "entry_price": fill_price,
                        "stop_price": fill_price * (Decimal(1) - risk.stop_loss_pct),
                        "setup_id": pending["setup_id"],
                        "opened_ms": bar["open_ms"],
                        "entry_equity": equity_at_entry,
                    }
                else:
                    rejections.append({"event_ms": bar["open_ms"], "reason": decision.reason})
            elif pending["action"] == "exit_long" and position is not None:
                quantity = position["quantity"]
                slippage = quantity * bar["open"] * risk.slippage_rate
                fill_price = bar["open"] - slippage / quantity
                fee = quantity * fill_price * risk.fee_rate
                proceeds = quantity * fill_price - fee
                cash += proceeds
                fees_paid += fee
                slippage_paid += slippage
                trades.append({"opened_at_ms": position["opened_ms"], "closed_at_ms": bar["open_ms"],
                               "net_return": cash / position["entry_equity"] - 1})
                position = None
            pending = None

        if position:
            held = max(1, (int(bar["available_ms"]) - int(position["opened_ms"])) // 3_600_000)
            decision_position = {**position, "bars_held": held}
        else:
            decision_position = None
        history = bars[max(0, index - WARMUP_BARS):index + 1]
        decision = spot_momentum_decision(history, symbol=symbol, position=decision_position)
        decision_trace.append({"available_ms": decision.get("decision_ms", bar["available_ms"]),
                               "action": decision["action"], "reason": decision["reason"]})
        pending = decision if decision["action"] in {"enter_long", "exit_long"} else None
        equity = cash + (position["quantity"] * bar["close"] if position else Decimal(0))
        peak_equity = max(peak_equity, equity)
        equity_curve.append(equity)

    ending_equity = cash + (position["quantity"] * bars[segment_end - 1]["close"] if position else Decimal(0))
    returns = [equity_curve[i] / equity_curve[i - 1] - 1 for i in range(1, len(equity_curve))]
    peak = equity_curve[0]
    max_drawdown = Decimal(0)
    for equity in equity_curve:
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)
    return {
        "starting_equity": str(starting_equity), "ending_equity": str(ending_equity),
        "net_return_pct": str((ending_equity / starting_equity - 1) * 100),
        "max_drawdown_pct": str(max_drawdown * 100), "trades": len(trades),
        "win_rate_pct": str(Decimal(sum(trade["net_return"] > 0 for trade in trades))
                             / Decimal(max(1, len(trades))) * 100),
        "estimated_fees_usd": str(fees_paid), "estimated_slippage_usd": str(slippage_paid),
        "fees_and_slippage_bps_per_side": "15", "open_position": position is not None,
        "trade_times": trades, "rejections": rejections, "decision_trace": decision_trace,
        "equity_curve": [str(value) for value in equity_curve],
        "bar_returns": [float(value) for value in returns],
    }


def _buy_and_hold(bars: list[dict[str, Any]], start: int, end: int, *,
                  starting_cash: Decimal, rules: SymbolRules,
                  fee_bps_per_side: Decimal = Decimal("10"),
                  slippage_bps_per_side: Decimal = Decimal("5")) -> dict[str, Any]:
    risk = CryptoRiskManager(fee_bps_per_side=fee_bps_per_side,
                             slippage_bps_per_side=slippage_bps_per_side)
    entry = bars[start]["open"]
    sizing = risk.check_entry(cash=starting_cash, equity=starting_cash, peak_equity=starting_cash,
                              price=entry, rules=rules, has_position=False)
    if not sizing.accepted:
        return {"ending_equity": str(starting_cash), "net_return_pct": "0", "trades": 0,
                "rejection_reason": sizing.reason}
    quantity = sizing.quantity
    entry_slippage = quantity * entry * risk.slippage_rate
    entry_fill = entry + entry_slippage / quantity
    entry_fee = quantity * entry_fill * risk.fee_rate
    cash_left = starting_cash - quantity * entry_fill - entry_fee
    equity_curve = [starting_cash]
    for index in range(start, end):
        equity_curve.append(cash_left + quantity * bars[index]["close"])
    exit_raw = bars[end - 1]["close"]
    exit_fill = exit_raw * (Decimal(1) - risk.slippage_rate)
    exit_fee = quantity * exit_fill * risk.fee_rate
    equity = cash_left + quantity * exit_fill - exit_fee
    peak = equity_curve[0]
    max_drawdown = Decimal(0)
    for value in equity_curve:
        peak = max(peak, value)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - value) / peak)
    returns = [float(equity_curve[i] / equity_curve[i - 1] - 1)
               for i in range(1, len(equity_curve)) if equity_curve[i - 1] != 0]
    sharpe = 0.0
    if len(returns) > 1 and stdev(returns) > 0:
        sharpe = sqrt(365) * (sum(returns) / len(returns)) / stdev(returns)
    return {
        "ending_equity": str(equity),
        "net_return_pct": str((equity / starting_cash - 1) * 100), "trades": 1,
        "max_drawdown_pct": str(max_drawdown * 100), "annualized_sharpe": sharpe,
    }


def run_spot_backtest(bars: list[dict[str, Any]], *, symbol: str, data_hash: str,
                      rules: SymbolRules | None = None) -> dict[str, Any]:
    """Evaluate the v1 transition on chronological 60/20/20 windows with warmup."""
    if len(bars) < 200:
        raise ValueError("At least 200 closed hourly bars are required for chronological splits.")
    if any(bars[i]["open_ms"] >= bars[i + 1]["open_ms"] for i in range(len(bars) - 1)):
        raise ValueError("Historical bars must be strictly chronological.")
    if any(bars[i + 1]["open_ms"] - bars[i]["open_ms"] != 3_600_000 for i in range(len(bars) - 1)):
        raise ValueError("Historical bars contain an hourly gap; no candles are synthesized.")
    n = len(bars)
    first, second = int(n * 0.6), int(n * 0.8)
    windows = (("design", 0, first), ("validation", first, second), ("holdout", second, n))
    effective_rules = rules or _REPLAY_RULES
    result: dict[str, Any] = {
        "symbol": symbol, "playbook": PLAYBOOK_ID, "timeframe": "1h", "data_hash": data_hash,
        "bar_count": n, "split": {"design": "60%", "validation": "20%", "holdout": "20%"},
        "research_only": True,
        "lot_rules": {"min_qty": str(effective_rules.min_qty), "step_size": str(effective_rules.step_size),
                      "min_notional": str(effective_rules.min_notional),
                      "basis": "current_exchange_rules" if rules is not None else "permissive_fixture_default"},
        "limitations": [
            "Spot momentum v1 transition is shared with paper; replay uses synthetic permissive lot filters.",
            "The $1/$5/$10 scenario uses the supplied current lot rules, which may differ from historical rules.",
            "Fees and slippage are fixed assumptions; historical spreads, impact, outages and filters are unknown.",
            "Orders execute at next candle open; paper current-quote fills can differ from this replay.",
            "Stops and expiry are close-confirmed; intrabar stop execution and partial liquidity are not modeled.",
            "Open positions are marked at the final close without a forced liquidation or exit cost.",
            "Each window starts flat; warmup candles inform the first decision but do not carry a portfolio "
            "across splits.",
        ],
        "baseline": {"no_trade": {"ending_equity": str(STARTING_EQUITY), "net_return_pct": "0", "trades": 0}},
        "windows": {},
    }
    for role, start, end in windows:
        strategy = _simulate(bars, segment_start=start, segment_end=end, symbol=symbol, rules=effective_rules)
        baseline = _buy_and_hold(bars, start, end, starting_cash=STARTING_EQUITY, rules=effective_rules)
        wallet_scenarios = {}
        for amount in (Decimal(1), Decimal(5), Decimal(10)):
            wallet_strategy = _simulate(bars, segment_start=start, segment_end=end, symbol=symbol,
                                        starting_equity=amount, rules=effective_rules)
            wallet_buy_hold = _buy_and_hold(bars, start, end, starting_cash=amount, rules=effective_rules)
            wallet_strategy.pop("equity_curve")
            wallet_strategy.pop("bar_returns")
            wallet_strategy.pop("decision_trace")
            wallet_trades = wallet_strategy.pop("trade_times")
            wallet_strategy["closed_trades"] = len(wallet_trades)
            wallet_strategy["trade_net_returns"] = [float(trade["net_return"]) for trade in wallet_trades]
            wallet_strategy["trade_times"] = [
                {key: value for key, value in trade.items() if key != "net_return"} for trade in wallet_trades
            ]
            wallet_scenarios[str(amount)] = {"strategy": wallet_strategy, "buy_and_hold": wallet_buy_hold}
        strategy.pop("equity_curve")
        strategy.pop("bar_returns")
        strategy.pop("decision_trace")
        trade_times = strategy.pop("trade_times")
        strategy["closed_trades"] = len(trade_times)
        strategy["trade_net_returns"] = [float(trade["net_return"]) for trade in trade_times]
        strategy["trade_times"] = [{key: value for key, value in trade.items() if key != "net_return"}
                                    for trade in trade_times]
        result["windows"][role] = {
            "start_utc": datetime.fromtimestamp(bars[start]["open_ms"] / 1000, UTC).isoformat(),
            "end_utc": datetime.fromtimestamp(bars[end - 1]["available_ms"] / 1000, UTC).isoformat(),
            "strategy": strategy, "buy_and_hold": baseline, "wallet_scenarios": wallet_scenarios,
        }
    result["onchain"] = {"status": "NOT_RUN", "reason": "No point-in-time historical launch universe."}
    return result
