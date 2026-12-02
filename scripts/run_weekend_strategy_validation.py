"""Reproduce the frozen Weekend ETH historical validation research artifact."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from backend.crypto.providers import binance_historical_candles, binance_symbol_rules
from backend.crypto.risk import SymbolRules
from backend.crypto.weekend_backtest import (
    run_weekend_eth_backtest,
    run_weekend_rolling_windows,
)

START = datetime(2024, 11, 29, tzinfo=UTC)
END = datetime(2026, 11, 29, tzinfo=UTC)
OUTPUT = Path("docs/research/crypto_weekend_eth_validation_20241129_20261129.json")
COST_SCENARIOS = {
    "base_30bps_round_trip": (Decimal("10"), Decimal("5")),
    "moderate_50bps_round_trip": (Decimal("15"), Decimal("10")),
    "stress_80bps_round_trip": (Decimal("25"), Decimal("15")),
}


def main() -> None:
    start_ms = int(START.timestamp() * 1000)
    end_ms = int(END.timestamp() * 1000) - 1
    bars, data_hash = binance_historical_candles(
        "ETHUSDT", start_ms, end_ms, interval="5m",
    )
    rules = SymbolRules(**binance_symbol_rules("ETHUSDT"))
    results = {}
    for scenario, (fee_bps, slippage_bps) in COST_SCENARIOS.items():
        results[scenario] = run_weekend_eth_backtest(
            bars, symbol="ETHUSDT", data_hash=data_hash, rules=rules,
            interval="5m", fee_bps_per_side=fee_bps,
            slippage_bps_per_side=slippage_bps,
            include_wallet_scenarios=scenario == "base_30bps_round_trip",
        )

    rolling = run_weekend_rolling_windows(
        bars, symbol="ETHUSDT", rules=rules, interval="5m", window_days=90,
        fee_bps_per_side=Decimal("10"), slippage_bps_per_side=Decimal("5"),
    )
    base_holdout = Decimal(results["base_30bps_round_trip"]["windows"]["holdout"]
                           ["strategy"]["net_return_pct"])
    rolling_returns = [Decimal(row["strategy"]["net_return_pct"]) for row in rolling]
    report = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "requested_range_utc": {"start_inclusive": START.isoformat(), "end_exclusive": END.isoformat()},
        "venue": "Binance Spot", "symbol": "ETHUSDT", "timeframe": "5m",
        "bar_count": len(bars), "data_hash": data_hash,
        "source_code": "https://github.com/CacheCarti/Crypto-Strategies/blob/main/strategies/weekend_season_eth_v6.py",
        "method": {
            "parameters_frozen": True,
            "chronological_split": "60/20/20, flat portfolio at each window start",
            "rolling_windows": "consecutive non-overlapping 90-day OOS blocks, flat portfolio per block",
            "market_context": "Source defaults NORMAL/0.0 because historical source regime series is unavailable.",
            "drawdown_guard": "If marked intrabar drawdown reaches 20%, liquidate at next candle open "
            "and lock entries for the window; a gap can exceed the threshold.",
            "fidelity_gaps": [
                "Source domain ETH/USDC is mapped to ETH/USDT because that is the historical public dataset available.",
                "Source report uses approximately six months; this check spans two years at the source "
                "5-minute resolution.",
                "Current exchange lot rules proxy for historical rules.",
                "Fixed fee/slippage scenarios do not reconstruct account-specific fees, historical spread, "
                "impact or outages.",
                "Intrabar stop/target collisions use stop-first OHLC handling; unresolved open positions are "
                "marked at final close.",
            ],
        },
        "lot_rules": {"min_qty": str(rules.min_qty), "step_size": str(rules.step_size),
                      "min_notional": str(rules.min_notional), "basis": "current_exchange_rules"},
        "scenarios": results,
        "rolling_90d_base_cost": rolling,
        "research_decision": (
            "REJECT_FOR_PAPER_VALIDATION"
            if base_holdout <= 0 or (rolling_returns and all(value <= 0 for value in rolling_returns))
            else "NEEDS_REVIEW_AND_MORE_EVIDENCE"
        ),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for scenario, result in results.items():
        print(scenario)
        for name, window in result["windows"].items():
            strategy = window["strategy"]
            baseline = window["buy_and_hold"]
            print(name, "strategy", strategy["net_return_pct"],
                  "trades", strategy["closed_trades"],
                  "max_dd", strategy["max_drawdown_pct"],
                  "buy_hold", baseline["net_return_pct"])
    print("rolling_90d_base_cost")
    for window in rolling:
        strategy = window["strategy"]
        baseline = window["buy_and_hold"]
        print(window["start_utc"], "strategy", strategy["net_return_pct"],
              "trades", strategy["closed_trades"],
              "max_dd", strategy["max_drawdown_pct"],
              "buy_hold", baseline["net_return_pct"])
    print("artifact", OUTPUT, "bars", len(bars), "data_hash", data_hash)


if __name__ == "__main__":
    main()
