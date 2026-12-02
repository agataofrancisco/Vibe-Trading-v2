"""Observe the frozen USDCAD H1 candidate without submitting an order."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from scripts.forex_observation_helpers import atr_from_frame

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STOP_ATR_MULTIPLIER = 1.5
REWARD_R = 2.0
STANDARD_LOT_UNITS = 100_000.0


def observe(
    symbol: str = "USDCAD",
    timeframe: str = "H1",
    bars: int = 120,
    fast_period: int = 20,
    slow_period: int = 50,
    strategy_name: str = "trend-ma-v1@atr-risk-observer",
) -> dict[str, object]:
    import backend.ctrader_client as ctd
    from backend.adapters.ctrader import adapter
    from scripts.backtest_multi_agent_ctrader import _connect

    _connect(timeout_sec=45)
    rows = ctd.get_ohlc_data(symbol, timeframe, bars)
    frame = pd.DataFrame(rows)
    frame["time"] = pd.to_datetime(frame["time"], utc=True)
    frame = frame.set_index("time").sort_index()
    close = frame["close"].astype(float)
    if fast_period <= 0 or slow_period <= fast_period:
        raise ValueError("slow_period must be greater than positive fast_period")
    if bars < slow_period + 14:
        raise ValueError("bars must include the slow average and ATR warm-up windows")
    fast = close.rolling(fast_period, min_periods=fast_period).mean()
    slow = close.rolling(slow_period, min_periods=slow_period).mean()
    atr = atr_from_frame(frame)
    last_close = float(close.iloc[-1])
    direction = "long" if fast.iloc[-1] > slow.iloc[-1] else "short" if fast.iloc[-1] < slow.iloc[-1] else "flat"
    quotes = ctd.get_spot_quotes([symbol])
    quote = quotes.get(symbol.upper(), {})
    entry = float(quote.get("ask" if direction == "long" else "bid", last_close))
    stop = None
    target = None
    if direction == "long":
        stop = entry - STOP_ATR_MULTIPLIER * atr
        target = entry + REWARD_R * STOP_ATR_MULTIPLIER * atr
    elif direction == "short":
        stop = entry + STOP_ATR_MULTIPLIER * atr
        target = entry - REWARD_R * STOP_ATR_MULTIPLIER * atr

    limits = adapter.get_symbol_limits(symbol).model_dump()
    minimum_lots = float(limits["min_lots"])
    margin = ctd.get_expected_margin(symbol, minimum_lots)
    quote_to_usd = 1.0 if symbol.endswith("USD") else 1.0 / entry
    risk_usd = abs(entry - stop) * minimum_lots * STANDARD_LOT_UNITS * quote_to_usd if stop else 0.0
    account = ctd.get_account_snapshot()
    balance = float(account.get("balance") or 0.0)
    return {
        "observed_at": datetime.now(UTC).isoformat(),
        "research_only": True,
        "paper_only": True,
        "orders_submitted": False,
        "strategy": strategy_name,
        "symbol": symbol,
        "timeframe": timeframe,
        "bars": len(frame),
        "bar_start": frame.index[0].isoformat(),
        "bar_end": frame.index[-1].isoformat(),
        "signal": direction,
        "last_close": last_close,
        "bid": quote.get("bid"),
        "ask": quote.get("ask"),
        "fast_ma_period": fast_period,
        "slow_ma_period": slow_period,
        "fast_ma": float(fast.iloc[-1]),
        "slow_ma": float(slow.iloc[-1]),
        "atr14": atr,
        "entry": entry if direction != "flat" else None,
        "stop_loss": stop,
        "take_profit": target,
        "minimum_lots": minimum_lots,
        "margin_at_minimum_lot": margin,
        "stop_risk_usd_estimate": round(risk_usd, 4),
        "account_balance": balance,
        "risk_fits_account": bool(risk_usd <= balance and margin.get("buy_margin", float("inf")) <= balance),
        "execution_action": "PAPER_OBSERVE_ONLY",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="USDCAD")
    parser.add_argument("--timeframe", default="H1")
    parser.add_argument("--bars", type=int, default=120)
    parser.add_argument("--fast-period", type=int, default=20)
    parser.add_argument("--slow-period", type=int, default=50)
    parser.add_argument("--strategy-name", default="trend-ma-v1@atr-risk-observer")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/research/forex_paper_observation_20261130.json")
    args = parser.parse_args()
    report = observe(
        args.symbol.upper(), args.timeframe.upper(), args.bars,
        args.fast_period, args.slow_period, args.strategy_name,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"paper observation: {args.output}")
    print(f"signal={report['signal']} risk_fits_account={report['risk_fits_account']} orders_submitted=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
