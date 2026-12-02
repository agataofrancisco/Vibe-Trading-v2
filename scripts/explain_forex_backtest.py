"""Export an operation-by-operation explanation for one frozen FX backtest."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.run_backtest_real import load_frame  # noqa: E402
from backend.services import studio_backtests  # noqa: E402
from scripts.run_forex_candidate_matrix import RULES  # noqa: E402

DATA_DIR = ROOT / "data" / "ctrader_history"


def explain(
    *,
    symbol: str = "USDCAD",
    timeframe: str = "H1",
    strategy: str = "trend-ma-v1",
    validation: str = "walk_forward",
    folds: int = 3,
    fee_bps: float = 0.5,
    spread_bps: float = 1.0,
    slippage_bps: float = 0.5,
) -> dict[str, object]:
    symbol = symbol.upper()
    timeframe = timeframe.upper()
    source = RULES[strategy]
    frame = studio_backtests._prepare_market_frame(
        load_frame(DATA_DIR / f"{symbol}_{timeframe}.csv"), timeframe
    )
    if validation == "out_of_sample":
        selected, kind, metadata = studio_backtests._validation_window(frame, validation)
        signal = studio_backtests._run_source_on_frame(source, selected)
        events: list[dict] = []
        metrics = studio_backtests._account_backtest(
            df=selected,
            sig=signal,
            timeframe=timeframe,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            spread_bps=spread_bps,
            position_size_pct=100.0,
            events_out=events,
        )
        for event in events:
            event["fold"] = 1
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "strategy": strategy,
            "validation": kind,
            "validation_metadata": metadata,
            "starting_equity": 1.0,
            "ending_equity": round(1.0 + float(metrics["Total Return [%]"]) / 100.0, 10),
            "metrics": metrics,
            "operations": events,
            "rejections": [],
            "rejection_policy": "offline accounting has no broker/risk gate; no order was submitted or rejected",
            "orders_submitted": False,
        }

    windows = studio_backtests._walk_forward_windows(frame, folds)
    fold_reports: list[dict[str, object]] = []
    all_events: list[dict] = []
    compounded = 1.0
    for fold_number, (train_end, test_start, test_end) in enumerate(windows, start=1):
        history = frame.iloc[:test_end].copy()
        history_signal = studio_backtests._run_source_on_frame(source, history)
        evaluation_start = max(0, test_start - 1)
        evaluation = frame.iloc[evaluation_start:test_end].copy()
        evaluation_signal = history_signal.reindex(evaluation.index).fillna(0.0)
        events: list[dict] = []
        metrics = studio_backtests._account_backtest(
            df=evaluation,
            sig=evaluation_signal,
            timeframe=timeframe,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            spread_bps=spread_bps,
            position_size_pct=100.0,
            events_out=events,
        )
        for event in events:
            event["fold"] = fold_number
        all_events.extend(events)
        fold_return = float(metrics["Total Return [%]"])
        compounded *= 1.0 + fold_return / 100.0
        fold_reports.append(
            {
                "fold": fold_number,
                "train_bars": train_end,
                "test_bars": test_end - test_start,
                "metrics": metrics,
                "operations": events,
            }
        )
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "strategy": strategy,
        "validation": "walk_forward",
        "starting_equity": 1.0,
        "ending_equity": round(compounded, 10),
        "metrics": {
            "total_return_pct": round((compounded - 1.0) * 100.0, 4),
            "operations": sum(1 for event in all_events if event["event"] == "entry"),
            "exits": sum(1 for event in all_events if event["event"] == "exit"),
            "marked_open_exits": sum(1 for event in all_events if event["status"] == "marked_open"),
        },
        "folds": fold_reports,
        "operations": all_events,
        "rejections": [],
        "rejection_policy": "offline accounting has no broker/risk gate; no order was submitted or rejected",
        "orders_submitted": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="USDCAD")
    parser.add_argument("--timeframe", default="H1")
    parser.add_argument("--strategy", choices=sorted(RULES), default="trend-ma-v1")
    parser.add_argument("--validation", choices=("walk_forward", "out_of_sample"), default="walk_forward")
    parser.add_argument("--output", type=Path, default=Path("docs/research/forex_backtest_explained_20261202.json"))
    args = parser.parse_args()
    report = explain(
        symbol=args.symbol,
        timeframe=args.timeframe,
        strategy=args.strategy,
        validation=args.validation,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["metrics"], indent=2))
    print(f"report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
