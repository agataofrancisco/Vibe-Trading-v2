"""Real-data backtest for the multi-agent trading pipeline.

This runner loads the CSVs produced by
:mod:`backend.fetch_ctrader_history` and replays the **full decision path**
used at runtime through the :class:`backend.agents.global_replay.GlobalReplayEngine`:

    deterministic agents -> Jev -> orchestrator -> global Risk Gate -> trade

Entry happens on the **next executable bar** after the signal bar closes (never
at the signal close), satisfying the "No fill at signal close" requirement.

Costs (spread, commission, slippage) and an adverse stop-gap fill are applied,
so the reported R is net of modelled execution costs. No order is ever sent.

Idempotency: no two trades are executed for the same ``proposal_id`` nor for the
same ``symbol + agent + strategy_version + bar_close`` combination; duplicates
are rejected and recorded.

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

from backend.core.clock import resolve_clock
from pathlib import Path
from typing import Any

import pandas as pd

# The backtest must never write learning outcomes to a remote database.
# JevStore reads DATABASE_URL at instantiation time; removing it forces the
# in-memory fallback and keeps the Aiven instance untouched.
os.environ.pop("DATABASE_URL", None)

from backend.agents.agent_replay import run_agent_replay  # noqa: E402
from backend.agents.replay_state import CostModel  # noqa: E402
from backend.agents.day_trader import DayTraderAgent  # noqa: E402
from backend.agents.scalper import ScalperAgent  # noqa: E402
from backend.agents.swing import SwingAgent  # noqa: E402
from backend.domain.models import EngineConfig  # noqa: E402
from backend.research.evaluator_bridge import outcome_from_trades  # noqa: E402
from backend.research.family_report import family_report  # noqa: E402
from backend.research.trial_ledger import (  # noqa: E402
    Candidate,
    TrialLedger,
    TrialWindow,
    evaluate_candidate,
)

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
    jev_mode: str = "deterministic",
    max_daily_stops_per_symbol: int = 5,
) -> EngineConfig:
    enabled = {name: name in enabled_agents for name in AGENT_FACTORY}
    # Research profile "open": no position, concurrency, trade-count, exposure,
    # loss-streak or drawdown caps. The ONLY entry brake is max_daily_stops_per_symbol
    # PER SYMBOL (stop-loss exits per symbol per UTC day). Per-trade risk stays at DEFAULT_RISK_PCT.
    free = 10_000
    return EngineConfig(
        default_symbol=symbol,
        default_timeframe="M15",
        risk_per_trade_pct=DEFAULT_RISK_PCT,
        max_daily_trades=free,
        max_open_positions=free,
        max_positions_per_symbol=free,
        max_daily_stops_per_symbol=max_daily_stops_per_symbol,
        multi_agent_enabled=True,
        agent_enabled=enabled,
        agent_min_quality={"scalper": 50.0, "day_trader": 50.0, "swing": 50.0},
        agent_min_confidence={"scalper": 0.50, "day_trader": 0.50, "swing": 0.50},
        agent_trade_risk_pct={name: DEFAULT_RISK_PCT for name in AGENT_FACTORY},
        agent_risk_budget_pct={name: 100.0 for name in AGENT_FACTORY},
        agent_daily_risk_budget_pct={name: 100.0 for name in AGENT_FACTORY},
        agent_max_trades_per_day={name: free for name in AGENT_FACTORY},
        agent_max_concurrent={name: free for name in AGENT_FACTORY},
        agent_max_consecutive_losses={name: 0 for name in AGENT_FACTORY},  # 0 = off
        jev_mode=jev_mode,
        jev_min_probability=0.40 if jev_min_probability is None else jev_min_probability,
        jev_learning_min_probability=0.40,
        jev_cold_start_enabled=jev_cold_start,
        max_spread_bps=8.0,
        max_total_exposure_pct=100.0,
        max_correlated_exposure_pct=100.0,
        max_drawdown_from_hwm_pct=100.0,
        daily_loss_limit_pct=50.0,  # schema maximum
        kill_switch=False,
    )


def _trade_dict(t: Any) -> dict[str, Any]:
    return {
        "agent": t.agent,
        "proposal_id": t.proposal_id,
        "symbol": t.symbol,
        "timeframe": t.timeframe,
        "direction": t.direction,
        "signal_at": t.signal_at.isoformat() if t.signal_at else None,
        "planned_entry": t.planned_entry,
        "entry": t.entry,
        "stop_loss": t.stop_loss,
        "take_profit": t.take_profit,
        "opened_at": t.opened_at.isoformat() if t.opened_at else None,
        "closed_at": t.closed_at.isoformat() if t.closed_at else None,
        "exit_reason": t.exit_reason,
        "gross_r": t.gross_r,
        "cost_r": t.cost_r,
        "net_r": t.net_r,
        "mtm_r": t.mtm_r,
        "unresolved": t.closed_at is None,
        "size_multiplier": t.size_multiplier,
        "final_risk": t.final_risk,
        "pnl_currency": t.pnl_currency,
        "jev_probability": t.jev_probability,
        "jev_recommendation": t.jev_recommendation,
    }


def _symbol_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    closed = [t for t in trades if not t["unresolved"]]
    wins = [t for t in closed if t["net_r"] > 0]
    losses = [t for t in closed if t["net_r"] < 0]
    gp = sum(max(0.0, t["net_r"]) for t in closed)
    gl = abs(sum(min(0.0, t["net_r"]) for t in closed))
    cum = peak = dd = 0.0
    for t in sorted(closed, key=lambda x: x["closed_at"]):
        cum += t["net_r"]
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return {
        "trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(closed)) if closed else 0.0,
        "expectancy_r": (sum(t["net_r"] for t in closed) / len(closed)) if closed else 0.0,
        "profit_factor": (gp / gl) if gl > 0 else None,
        "max_drawdown_r": dd,
        "unresolved": len(trades) - len(closed),
        "pnl_currency": sum(t["pnl_currency"] for t in closed),
    }


def run_portfolio(
    available: dict[str, dict[str, pd.DataFrame]],
    *,
    starting_equity: float,
    jev_min_probability: float | None = None,
    jev_cold_start: bool = True,
    enabled_agents: tuple[str, ...] = ("scalper", "day_trader", "swing"),
    jev_mode: str = "deterministic",
    max_daily_stops_per_symbol: int = 5,
) -> dict[str, Any]:
    """Replay all symbols in ONE global engine (shared equity, positions and limits)."""
    symbols = tuple(available)
    config = build_config(
        symbols[0],
        jev_min_probability=jev_min_probability,
        jev_cold_start=jev_cold_start,
        enabled_agents=enabled_agents,
        jev_mode=jev_mode,
        max_daily_stops_per_symbol=max_daily_stops_per_symbol,
    )
    agents = [AGENT_FACTORY[name]() for name in enabled_agents]

    cost_model = CostModel(
        spread_bps=1.0,
        commission_bps=0.5,
        slippage_bps=0.5,
        adverse_stop_gap=True,
    )
    result = run_agent_replay(
        available,
        config=config,
        agents=agents,
        cost_model=cost_model,
        jev_mode=jev_mode,
        starting_equity=starting_equity,
        primary_timeframe="M15",
    )
    trades = [_trade_dict(t) for t in result.trades]
    per_symbol = {
        sym: {
            "metrics": _symbol_metrics([t for t in trades if t["symbol"] == sym]),
            "bars": {tf: int(len(df)) for tf, df in available[sym].items()},
            "range": {
                tf: [df.index[0].isoformat(), df.index[-1].isoformat()]
                for tf, df in available[sym].items()
                if len(df)
            },
        }
        for sym in symbols
    }
    return {
        "agents": result.agents,
        "primary_timeframe": result.primary_timeframe,
        "jev_mode": result.jev_mode,
        "cost_model": cost_model.to_dict(),
        "starting_equity": result.starting_equity,
        "realized_equity": result.realized_equity,
        "ending_equity_incl_mtm": result.ending_equity,
        "metrics": result.metrics,
        "trades": trades,
        "unresolved": result.unresolved,
        "duplicates_rejected": result.duplicates_rejected,
        "cancelled_intents": result.cancelled_intents,
        "decisions": result.decisions,
        "symbols": per_symbol,
    }


def is_research_only(jev_min: float | None, cold_start: bool) -> list[str]:
    """Reasons why a run cannot count as G3 evidence (relaxed vs production)."""
    production = EngineConfig()
    reasons: list[str] = []
    effective = 0.40 if jev_min is None else jev_min
    if effective < production.jev_min_probability:
        reasons.append(
            f"jev_min_probability {effective} < production {production.jev_min_probability}"
        )
    if cold_start:
        reasons.append("jev_cold_start_enabled (learning threshold relaxation)")
    reasons.append("kill_switch disabled to avoid truncating the sample")
    reasons.append("open profile: position/concurrency/exposure/drawdown caps removed")
    return reasons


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
        "--jev-mode",
        default="deterministic",
        choices=("deterministic", "hybrid", "llm"),
        help="Jev mode. hybrid/llm need configured clients and an approved AI budget",
    )
    parser.add_argument(
        "--max-daily-stops-per-symbol",
        type=int,
        default=5,
        help="Only entry brake: stop-loss exits per symbol per UTC day before THAT symbol pauses (0 = off)",
    )
    parser.add_argument(
        "--agents",
        default="scalper,day_trader,swing",
        help="Comma-separated agents to run (scalper,day_trader,swing)",
    )
    parser.add_argument(
        "--family",
        default="exploratory:run_backtest_real",
        help="Trial-ledger family. Every run counts toward its Deflated Sharpe N. "
        "Pre-registered hypotheses must be registered first; 'exploratory:<slug>' is never promotable.",
    )
    parser.add_argument(
        "--window-role",
        default="design",
        choices=("design", "validation", "holdout"),
        help="Role of this data window. 'holdout' requires a frozen family and is single-use.",
    )
    parser.add_argument("--ledger-dir", default=None, help="Trial-ledger directory (default docs/research/ledger)")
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
    print("REAL-DATA BACKTEST - full pipeline via GlobalReplayEngine")
    print("=" * 72)
    print(f"Data dir        : {data_dir.resolve()}")
    print(f"Starting equity : ${starting_equity:.2f}")
    print(f"Risk per trade  : {DEFAULT_RISK_PCT:.2f}% (${starting_equity * DEFAULT_RISK_PCT / 100:.4f})")
    print(f"Engine          : GlobalReplayEngine (entry on next executable bar)")
    print(f"Jev mode        : {args.jev_mode}")
    print()

    for symbol, frames in available.items():
        print(f"[data] {symbol}: " + ", ".join(f"{tf}={len(df)}" for tf, df in frames.items()))
    run_kwargs = dict(
        starting_equity=starting_equity,
        jev_min_probability=args.jev_min,
        jev_cold_start=jev_cold_start,
        enabled_agents=enabled_agents,
        jev_mode=args.jev_mode,
        max_daily_stops_per_symbol=args.max_daily_stops_per_symbol,
    )
    # The run goes through the trial ledger: it is recorded before any metric
    # is reported, and it counts toward the family's Deflated Sharpe N.
    ledger = TrialLedger(args.ledger_dir)
    holder: dict[str, Any] = {}

    def _run(data):
        holder["payload"] = run_portfolio(data, **run_kwargs)
        return outcome_from_trades(holder["payload"]["metrics"], holder["payload"]["trades"])

    trial = evaluate_candidate(
        candidate=Candidate("run_backtest_real", {**run_kwargs, "enabled_agents": list(enabled_agents)}),
        family_id=args.family,
        window=TrialWindow(args.window_role),
        data=available,
        run=_run,
        ledger=ledger,
        origin="script",
    )
    payload = holder["payload"]
    selection = family_report(ledger, args.family, trial.candidate_hash)
    for symbol, info in payload["symbols"].items():
        m = info["metrics"]
        pf = f"{m['profit_factor']:.2f}" if m["profit_factor"] is not None else "n/a"
        print(
            f"  {symbol}: trades={m['trades']:>3}  win_rate={m['win_rate'] * 100:5.1f}%  "
            f"expectancy={m['expectancy_r']:+.3f}R  PF={pf}  "
            f"maxDD={m['max_drawdown_r']:.2f}R  unresolved={m['unresolved']}"
        )

    portfolio = _symbol_metrics(payload["trades"])
    portfolio["starting_equity"] = starting_equity
    portfolio["realized_equity"] = payload["realized_equity"]
    portfolio["ending_equity"] = payload["ending_equity_incl_mtm"]
    portfolio["return_pct"] = (payload["ending_equity_incl_mtm"] / starting_equity - 1.0) * 100.0
    portfolio["duplicates_rejected"] = len(payload["duplicates_rejected"])
    portfolio["cancelled_intents"] = len(payload["cancelled_intents"])
    fingerprint = data_fingerprint(used_paths)
    generated_at = resolve_clock(None).now().replace(tzinfo=timezone.utc).isoformat()
    research_reasons = is_research_only(args.jev_min, jev_cold_start)

    report = {
        "generated_at": generated_at,
        "data_dir": str(data_dir.resolve()),
        "data_fingerprint_sha256": fingerprint,
        "starting_equity": starting_equity,
        "risk_per_trade_pct": DEFAULT_RISK_PCT,
        "engine": "GlobalReplayEngine",
        "scope": "portfolio",
        "entry_policy": "next_bar_open",
        "research_only": bool(research_reasons),
        "research_only_reasons": research_reasons,
        "config": {
            "agents": list(enabled_agents),
            "jev_mode": args.jev_mode,
            "jev_min_probability": 0.40 if args.jev_min is None else args.jev_min,
            "jev_cold_start_enabled": jev_cold_start,
            "primary_timeframe": "M15",
            "profile": "open (only max_daily_stops_per_symbol brakes entries)",
            "max_daily_stops_per_symbol": args.max_daily_stops_per_symbol,
        },
        "portfolio": portfolio,
        "trial": {
            "trial_id": trial.trial_id,
            "family_id": trial.family_id,
            "candidate_hash": trial.candidate_hash,
            "window_role": args.window_role,
            "ledger": str(ledger.trials_path),
        },
        "selection_bias": selection,
        "run": payload,
    }

    report_path = Path(args.report) if args.report else data_dir / "backtest_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print()
    print("-" * 72)
    print("PORTFOLIO (single global replay: shared equity, positions and limits)")
    print("-" * 72)
    print(f"Trades            : {portfolio['trades']}")
    print(f"Win rate          : {portfolio['win_rate']*100:.1f}%")
    print(f"Expectancy        : {portfolio['expectancy_r']:+.3f}R")
    print(f"Profit factor     : {portfolio['profit_factor'] if portfolio['profit_factor'] is not None else 'n/a'}")
    print(f"Max drawdown      : {portfolio['max_drawdown_r']:.2f}R")
    print(f"Unresolved        : {portfolio['unresolved']}")
    print(f"Duplicates rejected: {portfolio['duplicates_rejected']}")
    print(f"Cancelled intents : {portfolio['cancelled_intents']}")
    print(f"Realized equity   : ${portfolio['realized_equity']:.4f}")
    if research_reasons:
        print("RESEARCH ONLY     : not G3 evidence -> " + "; ".join(research_reasons))
    dsr = (selection.get("dsr") or {}).get("dsr")
    print(f"Trial             : {trial.trial_id} in {args.family} (N={selection['n_trials']} trials)")
    print(f"Deflated Sharpe   : {dsr:.3f}" if dsr is not None else "Deflated Sharpe   : n/a (too few trades)")
    if selection.get("search_exhausted"):
        print("SEARCH EXHAUSTED  : the deflation threshold has caught up with the best result")
    print()
    print(f"STARTING TOTAL    : ${portfolio['starting_equity']:.2f}")
    print(f"REMAINING TOTAL   : ${portfolio['ending_equity']:.4f} (incl. MTM of unresolved)")
    print(f"RETURN            : {portfolio['return_pct']:+.2f}%")
    print()
    print(f"Report written to : {report_path.resolve()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
