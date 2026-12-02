"""Run the frozen first FX candidate matrix on cached cTrader bars.

The rules and cells are fixed in this file before the evaluator is called.
The existing Studio backtest kernel is reused; no parameters are optimized and
no broker action is possible.
"""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("TRIAL_LEDGER_DIR", str(ROOT / "docs" / "research" / "ledger" / "forex-candidate-matrix"))

from backend.run_backtest_real import load_frame  # noqa: E402
from backend.services import studio_backtests  # noqa: E402

DATA_DIR = ROOT / "data" / "ctrader_history"
# Frozen before this matrix: coverage + verified contract metadata + USD
# currency/session diversity.  This is not a performance ranking.
SYMBOLS = ("EURUSD", "USDJPY", "GBPUSD", "USDCAD")
TIMEFRAMES = ("M15", "H1")
_cost_multiplier = float(os.environ.get("FOREX_COST_MULTIPLIER", "1"))
_spread_bps = float(os.environ.get("FOREX_SPREAD_BPS", "1"))
COSTS = {
    "fee_bps": 0.5 * _cost_multiplier,
    "spread_bps": _spread_bps * _cost_multiplier,
    "slippage_bps": 0.5 * _cost_multiplier,
}

RULES = {
    "trend-ma-v1": """def signals(df):
    fast = df['close'].rolling(20, min_periods=20).mean()
    slow = df['close'].rolling(50, min_periods=50).mean()
    return fast.gt(slow).astype(float).where(slow.notna(), 0.0)
""",
    "mean-reversion-rsi-v1": """def signals(df):
    delta = df['close'].diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    rsi = 100 - (100 / (1 + gain / loss.replace(0, float('nan'))))
    long = rsi.lt(30).astype(float)
    short = rsi.gt(70).astype(float) * -1
    return (long + short).where(rsi.notna(), 0.0).replace(0, float('nan')).ffill().fillna(0.0)
""",
    "session-momentum-v1": """def signals(df):
    hour = df.index.hour
    active = (hour >= 7) & (hour < 12)
    prior_return = df['close'].pct_change(4)
    direction = prior_return.gt(0).astype(float) - prior_return.lt(0).astype(float)
    return direction.where(active, 0.0).fillna(0.0)
""",
}


def _paired_random_signal(signal: pd.Series, seed: int) -> pd.Series:
    """Randomize direction while preserving the candidate's state changes."""
    rng = random.Random(seed)
    output = pd.Series(0.0, index=signal.index, dtype=float)
    previous = 0.0
    direction = 0.0
    for index, value in signal.items():
        target = 1.0 if float(value) > 0 else (-1.0 if float(value) < 0 else 0.0)
        if target == 0.0:
            direction = 0.0
        elif target != previous:
            choices = (-1.0, 1.0) if direction == 0.0 else (-direction,)
            direction = float(rng.choice(choices))
        output.loc[index] = direction
        previous = target
    return output


def _paired_random_baseline(
    frame: pd.DataFrame,
    source: str,
    symbol: str,
    timeframe: str,
    costs: dict[str, float],
    seed: int = 20261130,
) -> dict[str, object]:
    """Run a deterministic paired random-direction baseline on walk-forward folds."""
    prepared = studio_backtests._prepare_market_frame(frame.copy(), timeframe)
    folds = studio_backtests._walk_forward_windows(prepared, 3)
    compounded = 1.0
    trades = 0.0
    weighted_wins = 0.0
    sharpes: list[float] = []
    max_drawdown = 0.0
    positive_folds = 0
    for fold_number, (train_end, test_start, test_end) in enumerate(folds):
        history = prepared.iloc[:test_end].copy()
        candidate_signal = studio_backtests._run_source_on_frame(source, history)
        evaluation_start = max(0, test_start - 1)
        evaluation = prepared.iloc[evaluation_start:test_end].copy()
        signal = candidate_signal.reindex(evaluation.index).fillna(0.0)
        random_signal = _paired_random_signal(signal, seed + fold_number)
        metrics = studio_backtests._account_backtest(
            df=evaluation,
            sig=random_signal,
            timeframe=timeframe,
            fee_bps=costs["fee_bps"],
            slippage_bps=costs["slippage_bps"],
            spread_bps=costs["spread_bps"],
            position_size_pct=100.0,
        )
        fold_return = float(metrics["Total Return [%]"])
        fold_trades = float(metrics["Number of Trades"])
        compounded *= 1.0 + fold_return / 100.0
        trades += fold_trades
        weighted_wins += fold_trades * float(metrics["Win Rate [%]"]) / 100.0
        sharpes.append(float(metrics["Sharpe"]))
        max_drawdown = min(max_drawdown, float(metrics["Max Drawdown [%]"]))
        positive_folds += int(fold_return > 0.0)
    return {
        "seed": seed,
        "paired_state_changes": True,
        "folds": len(folds),
        "positive_folds": positive_folds,
        "total_return_pct": round((compounded - 1.0) * 100.0, 4),
        "trades": round(trades, 4),
        "win_rate_pct": round(weighted_wins / trades * 100.0, 2) if trades else 0.0,
        "mean_sharpe": round(sum(sharpes) / len(sharpes), 3) if sharpes else 0.0,
        "max_drawdown_pct": round(max_drawdown, 2),
    }


def run() -> dict[str, object]:
    original_fetch = studio_backtests.data_fetcher.fetch_data
    frames: dict[tuple[str, str], object] = {}
    for symbol in SYMBOLS:
        for timeframe in TIMEFRAMES:
            path = DATA_DIR / f"{symbol}_{timeframe}.csv"
            if path.exists():
                frames[(symbol, timeframe)] = load_frame(path)

    def fetch_cached(symbol: str, timeframe: str, num_bars: int):
        frame = frames[(symbol.upper(), timeframe.upper())].copy()
        return frame.tail(num_bars), float(frame["close"].iloc[-1])

    studio_backtests.data_fetcher.fetch_data = fetch_cached
    results: dict[str, object] = {}
    try:
        selected_rules = RULES
        rule_filters = {
            item.strip() for item in os.environ.get("FOREX_RULE_FILTER", "").split(",") if item.strip()
        }
        if rule_filters:
            selected_rules = {rule_id: RULES[rule_id] for rule_id in rule_filters}
        pair_filter = {
            item.strip().upper() for item in os.environ.get("FOREX_PAIR_FILTER", "").split(",") if item.strip()
        }
        timeframe_filter = {
            item.strip().upper() for item in os.environ.get("FOREX_TIMEFRAME_FILTER", "").split(",") if item.strip()
        }
        for rule_id, source in selected_rules.items():
            for symbol in (item for item in SYMBOLS if not pair_filter or item in pair_filter):
                for timeframe in (item for item in TIMEFRAMES if not timeframe_filter or item in timeframe_filter):
                    key = f"{rule_id}:{symbol}:{timeframe}"
                    print(f"[run] {key}", flush=True)
                    try:
                        result = studio_backtests.run_strategy_code_backtest(
                            code=source,
                            symbol=symbol,
                            timeframe=timeframe,
                            num_bars=100_000,
                            strategy_name=rule_id,
                            validation_kind=os.environ.get("FOREX_VALIDATION_KIND", "walk_forward"),
                            walk_forward_folds=3,
                            position_size_pct=100.0,
                            **COSTS,
                        )
                        if os.environ.get("FOREX_VALIDATION_KIND", "walk_forward") == "walk_forward":
                            results[key] = {
                                **result,
                                "Baselines": {
                                    "no_trade": {
                                        "total_return_pct": 0.0,
                                        "trades": 0,
                                        "description": "No position; same evaluation window.",
                                    },
                                    "paired_random": _paired_random_baseline(
                                        frames[(symbol, timeframe)], source, symbol, timeframe, COSTS,
                                    ),
                                },
                            }
                        else:
                            results[key] = result
                    except Exception as exc:
                        results[key] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        studio_backtests.data_fetcher.fetch_data = original_fetch

    return {
        "research_only": True,
        "symbols": list(SYMBOLS),
        "timeframes": list(TIMEFRAMES),
        "rules": list(RULES),
        "costs": COSTS,
        "cells": results,
        "holdout": "NOT_OPENED",
        "orders_submitted": False,
    }


if __name__ == "__main__":
    output = Path(os.environ.get(
        "FOREX_MATRIX_OUTPUT",
        str(ROOT / "docs" / "research" / "forex_candidate_matrix_20261130.json"),
    ))
    output.write_text(json.dumps(run(), indent=2, default=str), encoding="utf-8")
    print(f"report: {output}")
