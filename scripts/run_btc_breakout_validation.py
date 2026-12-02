"""Replay predeclared BTC trading-range breakouts and cost sensitivities."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from backend.crypto.breakout_backtest import (
    LOOKBACKS,
    run_breakout_backtest,
    run_breakout_rolling_windows,
)
from backend.crypto.providers import binance_historical_candles, binance_symbol_rules
from backend.crypto.risk import SymbolRules

START = datetime(2017, 8, 18, tzinfo=UTC)
END = datetime(2026, 11, 29, tzinfo=UTC)
OUTPUT = Path("docs/research/crypto_btc_breakout_validation_20170818_20261129.json")
SCENARIOS = {
    "base_30bps_round_trip": (Decimal("10"), Decimal("5")),
    "moderate_50bps_round_trip": (Decimal("15"), Decimal("10")),
    "stress_80bps_round_trip": (Decimal("25"), Decimal("15")),
}


def main() -> None:
    start_ms = int(START.timestamp() * 1000)
    end_ms = int(END.timestamp() * 1000) - 1
    bars, data_hash = binance_historical_candles(
        "BTCUSDT", start_ms, end_ms, interval="1d", allow_gaps=True, skip_partial=True,
    )
    rules = SymbolRules(**binance_symbol_rules("BTCUSDT"))
    scenarios = {}
    for name, (fee_bps, slippage_bps) in SCENARIOS.items():
        scenarios[name] = run_breakout_backtest(
            bars, symbol="BTCUSDT", data_hash=data_hash, rules=rules,
            lookbacks=LOOKBACKS, fee_bps_per_side=fee_bps,
            slippage_bps_per_side=slippage_bps,
        )
    rolling = run_breakout_rolling_windows(
        bars, symbol="BTCUSDT", rules=rules, lookbacks=LOOKBACKS, window_days=365,
        fee_bps_per_side=Decimal("10"), slippage_bps_per_side=Decimal("5"),
    )
    base_holdout = scenarios["base_30bps_round_trip"]["windows"]["holdout"]["strategies"]
    returns = [Decimal(base_holdout[str(n)]["net_return_pct"]) for n in LOOKBACKS]
    research_decision = (
        "REJECT_FOR_PROFITABILITY_PROMOTION" if all(value <= 0 for value in returns)
        else "NEEDS_REVIEW_AND_MORE_EVIDENCE"
    )
    report = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "requested_range_utc": {"start_inclusive": START.isoformat(), "end_exclusive": END.isoformat()},
        "venue": "Binance Spot", "symbol": "BTCUSDT", "timeframe": "1d",
        "bar_count": len(bars), "data_hash": data_hash,
        "sources": [
            "https://www.reddit.com/r/algotrading/comments/1umdbce/backtested_the_dumbest_possible_trend_rule_on_btc/",
            "https://dirkgerritsen.nl/uploads/gerritsen_et_al_2020_bitcoin_trading_rules.pdf",
        ],
        "method": {
            "rule": "Buy when daily close exceeds prior N daily closes; exit when daily close falls below "
            "prior N daily closes.",
            "predeclared_lookbacks_days": list(LOOKBACKS),
            "execution": "Signals at daily close, fills at next daily open; one long or flat; no leverage.",
            "validation": "Chronological 60/20/20 plus consecutive annual flat-start windows; parameters unchanged.",
            "risk": "95% maximum exposure; 20% intrabar drawdown guard exits next daily open and locks "
            "entries for the window; gaps may exceed it.",
            "costs": "Fixed assumed fees and slippage per side; actual user account fee schedule is unknown.",
            "limitations": [
                "The academic paper tests older BTC daily data and notes transaction costs as future work; "
                "these results are a separate modern spot replay.",
                "One incomplete daily listing/outage candle is excluded; missing days are reported, never synthesized.",
            "Data begins with Binance Spot BTCUSDT history, not the paper's 2010 Bitcoin series.",
                "Current exchange lot rules proxy for historical rules.",
                "Daily OHLC does not identify the exact intraday path; unresolved positions are marked at "
                "the segment close.",
            ],
        },
        "lot_rules": {"min_qty": str(rules.min_qty), "step_size": str(rules.step_size),
                      "min_notional": str(rules.min_notional), "basis": "current_exchange_rules"},
        "scenarios": scenarios,
        "rolling_annual_base_cost": rolling,
        "research_decision": research_decision,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for scenario, result in scenarios.items():
        print(scenario)
        for window_name, window in result["windows"].items():
            print(window_name, "buy_hold", window["buy_and_hold"]["net_return_pct"])
            for lookback, strategy in window["strategies"].items():
                print("lookback", lookback, "return", strategy["net_return_pct"],
                      "trades", strategy["closed_trades"], "max_dd", strategy["max_drawdown_pct"])
    print("rolling_annual_base_cost")
    for window in rolling:
        summary = {lookback: row["net_return_pct"]
                   for lookback, row in window["strategies"].items()}
        print(window["start_utc"], summary, "buy_hold", window["buy_and_hold"]["net_return_pct"])
    print("decision", research_decision, "artifact", OUTPUT,
          "daily bars", len(bars), "data_hash", data_hash)


if __name__ == "__main__":
    main()
