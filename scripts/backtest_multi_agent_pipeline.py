from __future__ import annotations

"""Full-pipeline multi-agent walk-forward backtest on cTrader history.

Runs the real decision path (deterministic agents -> Jev -> Orchestrator ->
global Risk Gate) over continuous out-of-sample folds and resolves approved
trades with an explicit cost model (spread, commission, slippage) and adverse
stop-gap fills.  This script is read-only: it never places, modifies, or closes
orders.

Usage:
    python scripts/backtest_multi_agent_pipeline.py
    python scripts/backtest_multi_agent_pipeline.py --agents day_trader,swing --primary M15 --step 2
    python scripts/backtest_multi_agent_pipeline.py --agents swing --primary H4 --step 6
    python scripts/backtest_multi_agent_pipeline.py --agents scalper --primary M1 --step 5
    python scripts/backtest_multi_agent_pipeline.py --symbols XAUUSD --folds 3 --output -

Environment (loaded from backend/.env when present):
    CTRADER_CLIENT_ID, CTRADER_CLIENT_SECRET, CTRADER_ACCESS_TOKEN,
    CTRADER_ACCOUNT_ID, CTRADER_HOST_TYPE
"""

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_ENV_FILE = ROOT / "backend" / ".env"


def _load_env_file() -> None:
    if not _ENV_FILE.exists():
        return
    for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if key and os.environ.get(key) is None:
            os.environ[key] = value


# Must run before importing backend.ctrader_client, which reads credentials and
# the account id at import time.
_load_env_file()

import backend.ctrader_client as ctd  # noqa: E402
from backend.adapters.ctrader import adapter  # noqa: E402
from backend.agents.day_trader import DayTraderAgent  # noqa: E402
from backend.agents.replay_state import CostModel  # noqa: E402
from backend.research.kernel_walk_forward import walk_forward_on_kernel  # noqa: E402
from backend.research.trial_ledger import TrialLedger  # noqa: E402
from backend.agents.scalper import ScalperAgent  # noqa: E402
from backend.agents.swing import SwingAgent  # noqa: E402
from backend.domain.models import EngineConfig  # noqa: E402

AGENT_FRAMES: dict[str, tuple[str, ...]] = {
    "scalper": ("M1", "M5", "M15"),
    "day_trader": ("M15", "H1", "H4"),
    "swing": ("H4", "D1", "W1"),
}
AGENT_PRIMARY: dict[str, str] = {
    "scalper": "M1",
    "day_trader": "M15",
    "swing": "H4",
}
AGENT_FACTORY = {
    "scalper": ScalperAgent,
    "day_trader": DayTraderAgent,
    "swing": SwingAgent,
}
TIMEFRAME_ORDER = ("M1", "M5", "M15", "H1", "H4", "D1", "W1")
DEFAULT_STEP: dict[str, int] = {
    "M1": 5,
    "M5": 2,
    "M15": 2,
    "H1": 1,
    "H4": 6,
    "D1": 1,
    "W1": 1,
}
DEFAULT_BARS: dict[str, int] = {
    "M1": 5000,
    "M5": 3000,
    "M15": 3000,
    "H1": 3000,
    "H4": 3000,
    "D1": 500,
    "W1": 200,
}
# Explicit modelling assumptions, not broker-verified quotes.  Override with
# --spread-bps/--commission-bps/--slippage-bps when measured values are known.
DEFAULT_COST_PROFILES: dict[str, CostModel] = {
    "XAUUSD": CostModel(spread_bps=1.0, commission_bps=0.3, slippage_bps=0.5),
    "EURUSD": CostModel(spread_bps=0.3, commission_bps=0.5, slippage_bps=0.2),
    "GBPUSD": CostModel(spread_bps=0.4, commission_bps=0.5, slippage_bps=0.2),
    "US30": CostModel(spread_bps=1.5, commission_bps=0.5, slippage_bps=0.5),
    "NAS100": CostModel(spread_bps=1.5, commission_bps=0.5, slippage_bps=0.5),
}
FALLBACK_COST = CostModel(spread_bps=1.0, commission_bps=0.5, slippage_bps=0.5)


def _connect(timeout_sec: float = 90.0) -> None:
    account_id = int((os.environ.get("CTRADER_ACCOUNT_ID") or "0").strip() or 0)
    host_type = (os.environ.get("CTRADER_HOST_TYPE") or "demo").strip().lower()
    if account_id <= 0:
        raise RuntimeError("CTRADER_ACCOUNT_ID must be a positive integer.")
    if host_type not in {"demo", "live"}:
        raise RuntimeError("CTRADER_HOST_TYPE must be 'demo' or 'live'.")

    print(
        f"Connecting to cTrader {host_type} account {account_id} (read-only market data)...",
        flush=True,
    )
    adapter.start_transport(account_id=account_id, account_type=host_type)

    deadline = time.monotonic() + timeout_sec
    last_note = 0.0
    while time.monotonic() < deadline:
        if ctd.is_connected() and ctd.is_authorized() and ctd.symbol_name_to_id:
            print(
                f"Connected. {len(ctd.symbol_name_to_id)} symbols loaded.",
                flush=True,
            )
            return
        auth_error = ctd.get_auth_error()
        if auth_error:
            raise RuntimeError(f"cTrader authorization failed: {auth_error}")
        now = time.monotonic()
        if now - last_note >= 5:
            last_note = now
            print(
                "  waiting... connected=%s authorized=%s symbols=%d"
                % (
                    ctd.is_connected(),
                    ctd.is_authorized(),
                    len(ctd.symbol_name_to_id or {}),
                ),
                flush=True,
            )
        time.sleep(1.0)

    raise RuntimeError(
        "Timed out waiting for cTrader "
        f"(connected={ctd.is_connected()}, authorized={ctd.is_authorized()}, "
        f"symbols={len(ctd.symbol_name_to_id or {})})."
    )


def _fetch_frame(symbol: str, timeframe: str, bars: int):
    frame, live_price = adapter.get_bars(symbol, timeframe, bars)
    first = frame.index[0]
    last = frame.index[-1]
    print(
        f"  {symbol:<7} {timeframe:<4} {len(frame):>5} bars  "
        f"{first} .. {last}  last_close={live_price:.5f}",
        flush=True,
    )
    return frame


def _bars_plan(base: int | None) -> dict[str, int]:
    if base is None:
        return dict(DEFAULT_BARS)
    return {
        "M1": base,
        "M5": base,
        "M15": base,
        "H1": base,
        "H4": base,
        "D1": max(250, min(base, 600)),
        "W1": 200,
    }


def _resolve_primary(agents: list[str], requested: str | None) -> str:
    if requested:
        primary = requested.strip().upper()
        if primary not in TIMEFRAME_ORDER:
            raise ValueError(f"Unknown primary timeframe {primary!r}.")
        return primary
    candidates = {AGENT_PRIMARY[agent] for agent in agents}
    return min(candidates, key=lambda tf: TIMEFRAME_ORDER.index(tf))


def _cost_model_for(
    symbol: str,
    *,
    spread_bps: float | None,
    commission_bps: float | None,
    slippage_bps: float | None,
) -> CostModel:
    base = DEFAULT_COST_PROFILES.get(symbol.upper(), FALLBACK_COST)
    return CostModel(
        spread_bps=base.spread_bps if spread_bps is None else spread_bps,
        commission_bps=(
            base.commission_bps if commission_bps is None else commission_bps
        ),
        slippage_bps=base.slippage_bps if slippage_bps is None else slippage_bps,
        adverse_stop_gap=base.adverse_stop_gap,
    )


def _summary(payload: dict[str, Any]) -> str:
    lines = [
        "dataset: cTrader demo historical trendbars (net R after modelled costs)",
        "",
        "symbol   agents                 primary  trades  win_rate  net_exp_r  gross_exp_r  cost_r  profit_factor  max_dd_r  end_equity  return_pct  risk_rej  orch_rej  unresolved  kill",
        "-------  ---------------------  -------  ------  --------  ---------  -----------  ------  -------------  --------  ----------  ----------  --------  --------  ----------  ----",
    ]
    for key, result in payload["results"].items():
        if "error" in result:
            lines.append(f"{key:<7}  ERROR: {result['error']}")
            continue
        m = result["metrics"]
        g = result["gross_metrics"]
        stats = result["stats"]
        m.setdefault("max_drawdown_r", 0.0)
        pf = m.get("profit_factor")
        lines.append(
            f"{result['symbol']:<7}  {','.join(result['agents']):<21}  "
            f"{result['primary_timeframe']:<7}  {m['trades']:>6}  "
            f"{m['win_rate']:>8.3f}  {m['expectancy_r']:>9.3f}  "
            f"{g['expectancy_r']:>11.3f}  {m.get('avg_cost_r', 0.0):>6.3f}  "
            f"{(pf if pf is not None else float('nan')):>13.3f}  "
            f"{m['max_drawdown_r']:>8.1f}  {result['ending_equity']:>10.2f}  "
            f"{result['equity_metrics']['return_pct']:>10.2f}  "
            f"{stats['risk_rejected']:>8}  {stats['orchestrator_rejected']:>8}  "
            f"{stats['unresolved']:>10}  {str(result['kill_switch_triggered']):>4}"
        )
    if payload.get("errors"):
        lines.append("")
        lines.append("Fetch/run errors:")
        for key, message in payload["errors"].items():
            lines.append(f"  {key}: {message}")
    return "\n".join(lines)


def _agent_summary(result: dict[str, Any]) -> str:
    lines = []
    for agent, metrics in sorted(result.get("by_agent", {}).items()):
        pf = metrics.get("profit_factor")
        lines.append(
            f"    {agent:<10} proposals={metrics.get('proposals', 0):>4} "
            f"selected={metrics.get('selected', 0):>4} trades={metrics.get('trades', 0):>4} "
            f"win={metrics.get('win_rate', 0.0):.3f} "
            f"net_exp={metrics.get('expectancy_r', 0.0):.3f} "
            f"gross_exp={metrics.get('gross_expectancy_r', 0.0):.3f} "
            f"pf={(pf if pf is not None else float('nan')):.2f} "
            f"dd={metrics.get('max_drawdown_r', 0.0):.1f}"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--symbols",
        default="XAUUSD,EURUSD,GBPUSD",
        help="Comma-separated symbols (default: XAUUSD,EURUSD,GBPUSD).",
    )
    parser.add_argument(
        "--agents",
        default="day_trader,swing",
        help="Comma-separated agents (default: day_trader,swing).",
    )
    parser.add_argument(
        "--primary",
        default=None,
        help="Primary clock timeframe (default: finest enabled agent timeframe).",
    )
    parser.add_argument(
        "--step",
        type=int,
        default=None,
        help="Evaluation cadence in primary bars (default: per-timeframe plan).",
    )
    parser.add_argument("--folds", type=int, default=3, help="Forward test folds.")
    parser.add_argument(
        "--bars",
        type=int,
        default=None,
        help="Base bars for M1..H4 (default: per-timeframe plan).",
    )
    parser.add_argument(
        "--jev-mode",
        default="deterministic",
        choices=("deterministic", "hybrid", "llm"),
        help="Jev mode (default: deterministic, no network/cost).",
    )
    parser.add_argument(
        "--analyst",
        action="store_true",
        help="Enable the advisory DeepSeek analyst in hybrid mode.",
    )
    parser.add_argument(
        "--jev-min-probability",
        type=float,
        default=None,
        help="Jev probability threshold (default: uses config default 0.40 cold-start).",
    )
    parser.add_argument(
        "--spread-bps",
        type=float,
        default=None,
        help="Override the spread assumption for every symbol.",
    )
    parser.add_argument(
        "--commission-bps",
        type=float,
        default=None,
        help="Override the per-side commission assumption for every symbol.",
    )
    parser.add_argument(
        "--slippage-bps",
        type=float,
        default=None,
        help="Override the per-side slippage assumption for every symbol.",
    )
    parser.add_argument(
        "--enforce-kill-switch",
        action="store_true",
        help="Apply the real 8%% drawdown / 2%% daily-loss kill switch.",
    )
    parser.add_argument(
        "--loss-streak-limit",
        type=int,
        default=None,
        help=(
            "Override agent_max_consecutive_losses for the selected agents. "
            "Use 0 to disable the hard loss-streak pause (operator-review proxy)."
        ),
    )
    parser.add_argument(
        "--starting-equity",
        type=float,
        default=100_000.0,
        help="Starting equity for currency PnL (default: 100000).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/research/multi_agent_pipeline_walk_forward.json"),
        help="JSON output path. Use '-' to skip writing.",
    )
    parser.add_argument(
        "--family",
        default=None,
        help="Trial-ledger family (default: exploratory:pipeline:<agents>:<primary>).",
    )
    args = parser.parse_args()

    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    agents = [item.strip().lower() for item in args.agents.split(",") if item.strip()]
    unknown_agents = sorted(set(agents).difference(AGENT_FACTORY))
    if unknown_agents:
        print(f"Unknown agents: {', '.join(unknown_agents)}", file=sys.stderr)
        return 2
    if args.folds < 2:
        print("--folds must be >= 2.", file=sys.stderr)
        return 2

    try:
        primary = _resolve_primary(agents, args.primary)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    step = args.step if args.step is not None else DEFAULT_STEP[primary]
    if step < 1:
        print("--step must be >= 1.", file=sys.stderr)
        return 2

    bars_plan = _bars_plan(args.bars)
    needed_timeframes = sorted(
        {tf for agent in agents for tf in AGENT_FRAMES[agent]},
        key=lambda tf: TIMEFRAME_ORDER.index(tf),
    )
    if primary not in needed_timeframes:
        print(
            f"Primary timeframe {primary} is not in the fetched set "
            f"({', '.join(needed_timeframes)}).",
            file=sys.stderr,
        )
        return 2

    jev_client = None
    analyst_client = None
    if args.jev_mode != "deterministic":
        from backend.agents.jev_llm import JevClient

        jev_client = JevClient()
        if args.analyst:
            if args.jev_mode != "hybrid":
                print("--analyst requires --jev-mode hybrid.", file=sys.stderr)
                return 2
            from backend.agents.llm_analyst import AnalystClient, AnalystSettings

            settings = AnalystSettings.from_env()
            if settings.enabled:
                analyst_client = AnalystClient(settings)
            else:
                print("Analyst requested but disabled by environment.", file=sys.stderr)

    errors: dict[str, str] = {}
    try:
        _connect()
    except Exception as exc:  # pragma: no cover - live environment
        print(f"Connection failed: {exc}", file=sys.stderr)
        return 1

    frames: dict[tuple[str, str], Any] = {}
    for symbol in symbols:
        print(f"\nFetching {symbol} history...", flush=True)
        for timeframe in needed_timeframes:
            key = f"{symbol}:{timeframe}"
            try:
                frames[(symbol, timeframe)] = _fetch_frame(
                    symbol, timeframe, bars_plan[timeframe]
                )
            except Exception as exc:  # pragma: no cover - live environment
                errors[key] = str(exc)
                print(f"  {symbol:<7} {timeframe:<4} FAILED: {exc}", flush=True)
            time.sleep(0.4)

    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    if args.jev_min_probability is not None:
        if not 0.0 <= args.jev_min_probability <= 1.0:
            print("--jev-min-probability must be between 0.0 and 1.0.", file=sys.stderr)
            return 2
        config.jev_min_probability = float(args.jev_min_probability)
        config.jev_cold_start_enabled = False
    if args.loss_streak_limit is not None:
        if args.loss_streak_limit < 0:
            print("--loss-streak-limit must be >= 0.", file=sys.stderr)
            return 2
        config.agent_max_consecutive_losses = {
            agent: int(args.loss_streak_limit) for agent in agents
        }
    # Every symbol run is one trial: it counts toward the family's Deflated Sharpe N.
    ledger = TrialLedger()
    family_id = args.family or f"exploratory:pipeline:{'+'.join(sorted(agents))}:{primary.lower()}"
    if args.step is not None and args.step != 1:
        print("note: --step is ignored; the kernel evaluates every closed primary bar.", file=sys.stderr)
    if args.enforce_kill_switch:
        config.kill_switch = True
    results: dict[str, Any] = {}
    for symbol in symbols:
        run_key = symbol
        missing = [
            tf for tf in needed_timeframes if (symbol, tf) not in frames
        ]
        if missing:
            errors[run_key] = f"missing timeframes: {', '.join(missing)}"
            results[run_key] = {"error": errors[run_key]}
            continue
        symbol_frames = {tf: frames[(symbol, tf)] for tf in needed_timeframes}
        cost_model = _cost_model_for(
            symbol,
            spread_bps=args.spread_bps,
            commission_bps=args.commission_bps,
            slippage_bps=args.slippage_bps,
        )
        print(
            f"\nBacktesting {symbol} / {','.join(agents)} on {primary} "
            f"(step={step}, cost={cost_model.total_bps:.2f} bps)...",
            flush=True,
        )
        try:
            payload, trial = walk_forward_on_kernel(
                symbol,
                symbol_frames,
                config,
                agents_factory=lambda: [AGENT_FACTORY[agent]() for agent in agents],
                primary_timeframe=primary,
                folds=args.folds,
                cost_model=cost_model,
                ledger=ledger,
                family_id=family_id,
                starting_equity=args.starting_equity,
                jev_mode=args.jev_mode,
                jev_client=jev_client,
                analyst_client=analyst_client,
                candidate_config={
                    "agents": agents,
                    "jev_mode": args.jev_mode,
                    "jev_min_probability": args.jev_min_probability,
                    "loss_streak_limit": args.loss_streak_limit,
                    "cost_model": cost_model.to_dict(),
                },
            )
            payload["trial_id"] = trial.trial_id
            results[run_key] = payload
        except Exception as exc:  # pragma: no cover - live environment
            errors[run_key] = str(exc)
            results[run_key] = {"error": str(exc)}
            print(f"  FAILED: {exc}", flush=True)

    payload = {
        "dataset": (
            "ctrader_demo_history"
            if (os.environ.get("CTRADER_HOST_TYPE") or "demo").lower() == "demo"
            else "ctrader_live_history"
        ),
        "host_type": (os.environ.get("CTRADER_HOST_TYPE") or "demo").lower(),
        "fetched_at": datetime.now(UTC).isoformat(),
        "symbols": symbols,
        "agents": agents,
        "primary_timeframe": primary,
        "step": step,
        "folds": args.folds,
        "bars_requested": bars_plan,
        "timeframes": needed_timeframes,
        "jev_mode": args.jev_mode,
        "enforce_kill_switch": args.enforce_kill_switch,
        "loss_streak_limit": args.loss_streak_limit,
        "cost_model": {
            "formula": "total_bps = spread_bps + 2*commission_bps + 2*slippage_bps",
            "cost_r": "(entry * total_bps / 10000) / risk_distance",
            "profiles": {
                symbol: _cost_model_for(
                    symbol,
                    spread_bps=args.spread_bps,
                    commission_bps=args.commission_bps,
                    slippage_bps=args.slippage_bps,
                ).to_dict()
                for symbol in symbols
            },
            "adverse_stop_gap": True,
            "target_fill": "capped at take-profit",
        },
        "same_bar_policy": "stop loss wins when a bar touches both stop and target",
        "engine": "GlobalReplayEngine + ReplayPipelineDriver (entry at next bar open)",
        "trial_family": family_id,
        "results": results,
        "errors": errors,
    }

    print("\n" + _summary(payload))
    for result in results.values():
        if "error" in result:
            continue
        detail = _agent_summary(result)
        if detail:
            print(f"\n{result['symbol']} per-agent:")
            print(detail)
    if str(args.output) != "-":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
