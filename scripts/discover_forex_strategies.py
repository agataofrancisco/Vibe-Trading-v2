"""Build the pre-PnL inventory for ``discover-forex-algo-strategies``.

This command is deliberately read-only.  It consumes the cached cTrader
history and its manifest, but it does not connect to cTrader or run a
backtest.  Missing broker contract/cost metadata therefore remains
``NOT_TESTABLE`` instead of being replaced by guessed assumptions.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.research.forex_strategy_discovery import (  # noqa: E402
    FxPairCandidate,
    StrategyRule,
    form_shortlist,
    snapshot_bars,
)

TIMEFRAME_MINUTES = {"M15": 15, "H1": 60, "H4": 240, "D1": 1_440, "W1": 10_080}
DEFAULT_SYMBOLS = ("EURUSD", "USDJPY", "GBPUSD", "USDCAD", "AUDUSD", "USDCHF")


def _load_rows(path: Path) -> list[dict[str, object]]:
    frame = pd.read_csv(path, usecols=["timestamp", "open", "high", "low", "close", "volume"])
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
    return frame.to_dict(orient="records")


def _gaps(rows: list[dict[str, object]], timeframe: str) -> int:
    timestamps = pd.to_datetime([row["timestamp"] for row in rows], utc=True).sort_values()
    if len(timestamps) < 2:
        return 0
    expected = pd.to_timedelta(int(TIMEFRAME_MINUTES[timeframe]), unit="m")
    # FX has a weekend closure.  Count only gaps smaller than the normal
    # weekend break; missing weekend candles are not data-quality failures.
    deltas = timestamps.to_series().diff().dropna()
    return int(((deltas > expected) & (deltas < pd.to_timedelta(3, unit="d"))).sum())


def _default_rules() -> list[StrategyRule]:
    return [
        StrategyRule(
            "session-v1", "session", (),
            "long/short from the signed prior-session return",
            "next executable bar after session signal", "fixed ATR distance",
            "session close or stop", "cancel after one session", ("H1",),
            "historical session effects may persist after retail costs",
        ),
        StrategyRule(
            "trend-ma-v1", "trend_momentum", ("MA",),
            "long when MA20 crosses above MA50; short on inverse cross",
            "next executable bar after closed cross", "fixed ATR distance",
            "inverse cross or stop", "no signal while warmup is incomplete", ("H1", "H4"),
            "simple trend filters may survive outside-sample better than tuned variants",
        ),
        StrategyRule(
            "mean-reversion-rsi-v1", "mean_reversion", ("RSI", "Bollinger"),
            "fade a closed-bar RSI extreme at the outer Bollinger band",
            "next executable bar after re-entry signal", "fixed ATR distance",
            "middle band, timeout, or stop", "cancel if volatility regime is undefined", ("H1",),
            "extreme moves may revert, but only net performance is admissible",
        ),
    ]


def build_inventory(data_dir: Path, symbols: tuple[str, ...]) -> dict[str, object]:
    manifest_path = data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    files: dict[str, object] = {}
    pairs: list[FxPairCandidate] = []
    for symbol in symbols:
        available = sorted(data_dir.glob(f"{symbol}_*.csv"))
        coverage: dict[str, object] = {}
        for path in available:
            timeframe = path.stem.rsplit("_", 1)[-1]
            if timeframe not in TIMEFRAME_MINUTES:
                continue
            rows = _load_rows(path)
            snapshot = snapshot_bars(
                symbol, timeframe, rows, source=str(path), bid_ask_available=False,
                approximation="OHLC-only cTrader snapshot; bid/ask unavailable",
                gaps=_gaps(rows, timeframe),
            )
            coverage[timeframe] = asdict(snapshot)
        reason = "missing broker costs and volume/margin metadata"
        pairs.append(FxPairCandidate(
            symbol=symbol,
            broker_available=bool(available),
            history_bars={tf: int(item["bars"]) for tf, item in coverage.items()},
            verified_costs=False,
            minimum_lots=None,
            lot_step=None,
            quote_currency="USD" if symbol.endswith("USD") else None,
            conversion_ready=False,
            rationale="historical coverage present; liquidity is not treated as profitability",
            not_testable_reason=None if not available else reason,
        ))
        files[symbol] = coverage

    shortlist = form_shortlist(pairs)
    return {
        "research_only": True,
        "pnl_consulted": False,
        "source_manifest": manifest,
        "data_directory": str(data_dir),
        "pairs": [asdict(pair) for pair in pairs],
        "shortlist": {
            "selected": [pair.symbol for pair in shortlist.selected],
            "excluded": [
                {"symbol": pair.symbol, "reason": pair.not_testable_reason or "shortlist capacity/data criteria"}
                for pair in shortlist.excluded
            ],
            "criteria": list(shortlist.criteria),
            "status": "NOT_TESTABLE" if not shortlist.selected else "FROZEN",
        },
        "candidate_rules": [asdict(rule) for rule in _default_rules()],
        "coverage": files,
        "next_blocker": (
            "Obtain verified cTrader symbol contract metadata and observed costs "
            "before freezing PnL cells."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data" / "ctrader_history")
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "research" / "forex_discovery_inventory.json")
    args = parser.parse_args(argv)
    symbols = tuple(item.strip().upper() for item in args.symbols.split(",") if item.strip())
    report = build_inventory(args.data_dir, symbols)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"inventory: {args.output}")
    print(
        f"pairs: {len(report['pairs'])}; selected: "
        f"{len(report['shortlist']['selected'])}; status: {report['shortlist']['status']}"
    )
    print("No PnL was consulted and no broker order was sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
