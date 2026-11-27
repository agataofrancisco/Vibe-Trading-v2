"""Real-data backtest for the multi-agent trading pipeline.

This runner loads the CSVs produced by
:mod:`backend.fetch_ctrader_history` and replays the **full decision path**
used at runtime:

    deterministic agents -> Jev -> orchestrator -> global Risk Gate -> trade

Costs (spread, commission, slippage) and an adverse stop-gap fill are applied,
so the reported R is net of modelled execution costs. No order is ever sent.

The portfolio figure is computed from a **$10.00 starting equity with 1% risk
per trade** (i.e. $0.10 of risk per trade), as required by the acceptance
protocol.

Usage (from the repository root):

    python -m backend.run_backtest_real --symbols XAUUSD,EURUSD,GBPUSD

The JSON report is written to ``data/ctrader_history/backtest_report.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

# The backtest must never write learning outcomes to a remote database.
# JevStore reads DATABASE_URL at instantiation time; removing it forces the
# in-memory fallback and keeps the Aiven instance untouched.
os.environ.pop("DATABASE_URL", None)

from backend.agents.pipeline_replay import (  # noqa: E402
    CostModel,
    replay_pipeline_walk_forward,
)
from backend.agents.day_trader import DayTraderAgent  # noqa: E402
from backend.agents.scalper import ScalperAgent  # noqa: E402
from backend.agents.swing import SwingAgent  # noqa: E402
from backend.domain.models import EngineConfig  # noqa: E402

AGENT_FACTORY = {
    "scalper": ScalperAgent,
    "day_trader": DayTraderAgent,
    "swing": SwingAgent,
}

DEFAULT_DATA_DIR = Path("data/ctrader_history")
DEFAULT_STARTING_EQUITY = 10.0
DEFAULT_RISK_PCT = 1.0
TIMEFRAME_ORDER = ("M15", "H1", "H4", "D1", "W1")


def load_frame(path: Path) -> pd.DataFrame:
    """Load one cached CSV as a tz-naive UTC OHLCV frame."""
    frame = pd.read_csv(path)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
    frame = frame.set_index("timestamp").sort_index()
    frame.index = frame.index.tz_convert("UTC").tz_localize(None)
    frame = frame[["open", "high", "low", "close", "volume"]].astype(float)
    frame = frame[~frame.index.duplicated(keep="last")]
    return frame


def load_symbol_frames(data_dir: Path, symbol: str) -> dict[str, pd.DataFrame]:
    frames: dict[str, pd.DataFrame] = {}
    for timeframe in TIMEFRAME_ORDER:
        path = data_dir / f"{symbol}_{timeframe}.csv"
        if path.exists():
            frames[timeframe] = load_frame(path)
    return frames


def data_fingerprint(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def build_config(
    symbol: str,
    *,
    jev_min_probability: float | None = None,
    jev_cold_start: bool = True,
    enabled_agents: tuple[str, ...] = ("scalper", "day_trader", "swing"),
) -> EngineConfig:
    enabled = {name: name in enabled_agents for name in AGENT_FACTORY}
    return EngineConfig(
        default_symbol=symbol,
        default_timeframe="M15",
        risk_per_trade_pct=DEFAULT_RISK_PCT,
        max_daily_trades=20,
        max_open_positions=1,
        max_positions_per_symbol=1,
        multi_agent_enabled=True,
        agent_enabled=enabled,
        agent_min_quality={"scalper": 50.0, "day_trader": 50.0, "swing": 50.0},
        agent_min_confidence={"scalper": 0.50, "day_trader": 0.50, "swing": 0.50},
        agent_risk_budget_pct={"scalper": DEFAULT_RISK_PCT, "day_trader": DEFAULT_RISK_PCT, "swing": DEFAULT_RISK_PCT},
        # Daily risk budgets must allow the documented trade caps: a 1% daily
        # budget would permit only one full-size trade per agent per day.
        agent_daily_risk_budget_pct={"scalper": 10.0, "day_trader": 5.0, "swing": 3.0},
        agent_max_trades_per_day={"scalper": 10, "day_trader": 5, "swing": 3},
        agent_max_concurrent={"scalper": 1, "day_trader": 1, "swing": 1},
        agent_max_consecutive_losses={"scalper": 5, "day_trader": 5, "swing": 5},
        jev_mode="deterministic",
        jev_min_probability=0.40 if jev_min_probability is None else jev_min_probability,
        jev_learning_min_probability=0.40,
        jev_cold_start_enabled=jev_cold_start,
        max_spread_bps=8.0,
        max_drawdown_from_hwm_pct=15.0,
        daily_loss_limit_pct=5.0,
        kill_switch=False,
    )


def aggregate_trades(results: dict[str, Any], starting_equity: float) -> dict[str, Any]:
    trades: list[dict[str, Any]] = []
    unresolved_total = 0
    for payload in results.values():
        trades.extend(payload["trades"])
        unresolved_total += int(payload.get("stats", {}).get("unresolved", 0))

    trades.sort(key=lambda item: item["closed_at"] or "")
    resolved = [t for t in trades if not t.get("unresolved", False)]
    wins = [t for t in resolved if t["net_r"] > 0]
    losses = [t for t in resolved if t["net_r"] < 0]
    gross_profit = sum(max(0.0, t["net_r"]) for t in resolved)
    gross_loss = abs(sum(min(0.0, t["net_r"]) for t in resolved))
    net_r = sum(t["net_r"] for t in resolved)
    pnl = sum(t["pnl_currency"] for t in resolved)

    equity = starting_equity
    peak = equity
    max_dd_pct = 0.0
    cumulative_r = 0.0
    peak_r = 0.0
    max_dd_r = 0.0
    for trade in resolved:
        equity += trade["pnl_currency"]
        peak = max(peak, equity)
        if peak > 0:
            max_dd_pct = max(max_dd_pct, (peak - equity) / peak * 100.0)
        cumulative_r += trade["net_r"]
        peak_r = max(peak_r, cumulative_r)
        max_dd_r = max(max_dd_r, peak_r - cumulative_r)

    return {
        "starting_equity": starting_equity,
        "ending_equity": starting_equity + pnl,
        "net_pnl_currency": pnl,
        "return_pct": (pnl / starting_equity * 100.0) if starting_equity > 0 else 0.0,
        "trades": len(resolved),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(resolved)) if resolved else 0.0,
        "expectancy_r": (net_r / len(resolved)) if resolved else 0.0,
        "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else None,
        "net_r_total": net_r,
        "max_drawdown_r": max_dd_r,
        "max_drawdown_pct": max_dd_pct,
        "unresolved": unresolved_total,
        "avg_cost_r": (sum(t["cost_r"] for t in resolved) / len(resolved)) if resolved else 0.0,
    }


def run_symbol(
    symbol: str,
    frames: dict[str, pd.DataFrame],
    *,
    starting_equity: float,
    jev_min_probability: float | None = None,
    jev_cold_start: bool = True,
    enabled_agents: tuple[str, ...] = ("scalper", "day_trader", "swing"),
) -> dict[str, Any]:
    config = build_config(
        symbol,
        jev_min_probability=jev_min_probability,
        jev_cold_start=jev_cold_start,
        enabled_agents=enabled_agents,
    )
    agents = [AGENT_FACTORY[name]() for name in enabled_agents]
    cost_model = CostModel(
        spread_bps=1.0,
        commission_bps=0.5,
        slippage_bps=0.5,
        adverse_stop_gap=True,
    )
    result = replay_pipeline_walk_forward(
        symbol=symbol,
        frames=frames,
        config=config,
        primary_timeframe="M15",
        folds=3,
        step=1,
        lookback=300,
        cost_model=cost_model,
        min_train_bars=100,
        min_test_bars=30,
        jev_mode="deterministic",
        starting_equity=starting_equity,
        agents=agents,
        enforce_kill_switch=False,
    )
    payload = result.to_dict()
    payload["cost_model"] = cost_model.to_dict()
    payload["bars"] = {tf: int(len(frame)) for tf, frame in frames.items()}
    payload["range"] = {
        tf: [frame.index[0].isoformat(), frame.index[-1].isoformat()]
        for tf, frame in frames.items()
        if len(frame)
    }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--symbols",
        default="XAUUSD,EURUSD,GBPUSD",
        help="Comma-separated symbols to replay",
    )
    parser.add_argument(
        "--data-dir",
        default=str(DEFAULT_DATA_DIR),
        help="Directory containing the cached CSVs",
    )
    parser.add_argument(
        "--equity",
        type=float,
        default=DEFAULT_STARTING_EQUITY,
        help="Starting equity in account currency",
    )
    parser.add_argument(
        "--report",
        default=None,
        help="Path for the JSON report (defaults to <data-dir>/backtest_report.json)",
    )
    parser.add_argument(
        "--jev-min",
        type=float,
        default=None,
        help="Override Jev minimum probability (default: 0.40 with cold start)",
    )
    parser.add_argument(
        "--no-cold-start",
        action="store_true",
        help="Disable the cold-start Jev override so --jev-min is enforced",
    )
    parser.add_argument(
        "--agents",
        default="scalper,day_trader,swing",
        help="Comma-separated agents to run (scalper,day_trader,swing)",
    )
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    if not data_dir.exists():
        raise SystemExit(
            f"Data directory {data_dir} does not exist. Run "
            "`python -m backend.fetch_ctrader_history` first."
        )

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    starting_equity = float(args.equity)
    enabled_agents = tuple(
        name.strip().lower() for name in args.agents.split(",") if name.strip()
    )
    unknown_agents = [name for name in enabled_agents if name not in AGENT_FACTORY]
    if unknown_agents:
        raise SystemExit(f"Unknown agents: {unknown_agents}")
    jev_cold_start = not args.no_cold_start

    available = {}
    used_paths: list[Path] = []
    for symbol in symbols:
        frames = load_symbol_frames(data_dir, symbol)
        if not frames:
            print(f"[skip] no cached data for {symbol}")
            continue
        if "M15" not in frames:
            print(f"[skip] {symbol} has no M15 frame (required as trigger)")
            continue
        available[symbol] = frames
        for timeframe in frames:
            used_paths.append(data_dir / f"{symbol}_{timeframe}.csv")

    if not available:
        raise SystemExit("No usable symbol/timeframe data found.")

    print("=" * 72)
    print("REAL-DATA BACKTEST - full pipeline (agents -> Jev -> Risk Gate)")
    print("=" * 72)
    print(f"Data dir        : {data_dir.resolve()}")
    print(f"Starting equity : ${starting_equity:.2f}")
    print(f"Risk per trade  : {DEFAULT_RISK_PCT:.2f}% (${starting_equity * DEFAULT_RISK_PCT / 100:.4f})")
    print(f"Cost model      : spread 1.0bps, commission 0.5bps/side, slippage 0.5bps/side")
    print(f"Jev mode        : deterministic (no LLM, no paid credits)")
    print()

    results: dict[str, Any] = {}
    for symbol, frames in available.items():
        print(f"[replay] {symbol}: " + ", ".join(f"{tf}={len(df)}" for tf, df in frames.items()))
        payload = run_symbol(
            symbol,
            frames,
            starting_equity=starting_equity,
            jev_min_probability=args.jev_min,
            jev_cold_start=jev_cold_start,
            enabled_agents=enabled_agents,
        )
        results[symbol] = payload
        metrics = payload["metrics"]
        print(
            f"  trades={metrics['trades']:>3}  wins={metrics['wins']:>3}  "
            f"losses={metrics['losses']:>3}  win_rate={metrics['win_rate']*100:5.1f}%  "
            f"expectancy={metrics['expectancy_r']:+.3f}R  "
            f"PF={metrics['profit_factor'] if metrics['profit_factor'] is not None else 'n/a'}  "
            f"maxDD={metrics['max_drawdown_r']:.2f}R  "
            f"unresolved={metrics['unresolved']}"
        )
        print(
            f"  proposals={payload['metrics'].get('proposals', 0)}  "
            f"selected={payload['metrics'].get('selected', 0)}  "
            f"risk_rejected={payload['metrics'].get('risk_rejected', 0)}  "
            f"orchestrator_rejected={payload['metrics'].get('orchestrator_rejected', 0)}  "
            f"cycles={payload['snapshots_processed']}"
        )
        print(
            f"  equity ${payload['starting_equity']:.2f} -> ${payload['ending_equity']:.2f}  "
            f"({(payload['ending_equity'] / payload['starting_equity'] - 1.0) * 100.0:+.2f}%)"
        )

    portfolio = aggregate_trades(results, starting_equity)
    fingerprint = data_fingerprint(used_paths)
    generated_at = datetime.now(timezone.utc).isoformat()

    report = {
        "generated_at": generated_at,
        "data_dir": str(data_dir.resolve()),
        "data_fingerprint_sha256": fingerprint,
        "starting_equity": starting_equity,
        "risk_per_trade_pct": DEFAULT_RISK_PCT,
        "config": {
            "agents": list(enabled_agents),
            "jev_min_probability": 0.40 if args.jev_min is None else args.jev_min,
            "jev_cold_start_enabled": jev_cold_start,
            "primary_timeframe": "M15",
            "folds": 3,
        },
        "cost_model": {
            "spread_bps": 1.0,
            "commission_bps": 0.5,
            "slippage_bps": 0.5,
            "adverse_stop_gap": True,
        },
        "portfolio": portfolio,
        "symbols": results,
    }

    report_path = Path(args.report) if args.report else data_dir / "backtest_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print()
    print("-" * 72)
    print("PORTFOLIO (additive, each symbol independently risked on the same base)")
    print("-" * 72)
    print(f"Trades            : {portfolio['trades']}")
    print(f"Win rate          : {portfolio['win_rate']*100:.1f}%")
    print(f"Expectancy        : {portfolio['expectancy_r']:+.3f}R")
    print(f"Profit factor     : {portfolio['profit_factor'] if portfolio['profit_factor'] is not None else 'n/a'}")
    print(f"Net R             : {portfolio['net_r_total']:+.3f}R")
    print(f"Max drawdown      : {portfolio['max_drawdown_r']:.2f}R / {portfolio['max_drawdown_pct']:.2f}%")
    print(f"Unresolved        : {portfolio['unresolved']}")
    print(f"Net PnL           : ${portfolio['net_pnl_currency']:+.4f}")
    print()
    print(f"STARTING TOTAL    : ${portfolio['starting_equity']:.2f}")
    print(f"REMAINING TOTAL   : ${portfolio['ending_equity']:.4f}")
    print(f"RETURN            : {portfolio['return_pct']:+.2f}%")
    print()
    print(f"Report written to : {report_path.resolve()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
