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

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_ENV_FILE = ROOT / "backend" / ".env"


def _load_env_file() -> None:
    if _ENV_FILE.exists():
        load_dotenv(_ENV_FILE, override=False)


# Must run before importing backend.ctrader_client, which reads credentials and
# the account id at import time.
_load_env_file()

from backend.adapters.ctrader import adapter  # noqa: E402
from backend.agents.day_trader import DayTraderAgent  # noqa: E402
from backend.agents.replay_state import CostModel  # noqa: E402
from backend.agents.scalper import ScalperAgent  # noqa: E402
from backend.agents.swing import SwingAgent  # noqa: E402
from backend.domain.models import EngineConfig  # noqa: E402
from backend.research.backtest_diagnostics import agent_table, summary_table, trace_agents  # noqa: E402
from backend.research.ctrader_history import connect_readonly  # noqa: E402
from backend.research.kernel_walk_forward import walk_forward_on_kernel  # noqa: E402
from backend.research.pipeline_backtest_cli import (  # noqa: E402
    arms_table,
    build_model_clients,
    build_parser,
    remove_position_caps,
)
from backend.research.trial_ledger import TrialLedger  # noqa: E402
from backend.run_backtest_real import load_frame  # noqa: E402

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


def main() -> int:
    args = build_parser(__doc__).parse_args()

    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    agents = [item.strip().lower() for item in args.agents.split(",") if item.strip()]
    unknown_agents = sorted(set(agents).difference(AGENT_FACTORY))
    if unknown_agents:
        print(f"Unknown agents: {', '.join(unknown_agents)}", file=sys.stderr)
        return 2
    if args.day_trader_pattern and agents != ["day_trader"]:
        print("--day-trader-pattern requires --agents day_trader.", file=sys.stderr)
        return 2
    if args.folds < 2:
        print("--folds must be >= 2.", file=sys.stderr)
        return 2
    if args.starting_equity <= 10 and not args.broker_reality:
        print("A $10 replay requires --broker-reality; percentage scaling is not executable sizing.",
              file=sys.stderr)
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

    if args.analyst and args.jev_mode != "hybrid":
        print("--analyst requires --jev-mode hybrid.", file=sys.stderr)
        return 2
    if args.model_min_quality is not None and not 0.0 <= args.model_min_quality <= 100.0:
        print("--model-min-quality must be between 0 and 100.", file=sys.stderr)
        return 2
    if args.jev_mode != "deterministic" and not os.environ.get("OPENROUTER_API_KEY"):
        print("OPENROUTER_API_KEY is required for external Jev.", file=sys.stderr)
        return 2

    jev_client, analyst_client, model_usage, client_error = build_model_clients(args)
    if client_error:
        print(client_error, file=sys.stderr)
        return 2

    errors: dict[str, str] = {}
    if args.data_dir is None or args.broker_reality:
        try:
            connect_readonly()
        except Exception as exc:  # pragma: no cover - live environment
            print(f"Connection failed: {exc}", file=sys.stderr)
            return 1

    frames: dict[tuple[str, str], Any] = {}
    for symbol in symbols:
        print(f"\nFetching {symbol} history...", flush=True)
        for timeframe in needed_timeframes:
            key = f"{symbol}:{timeframe}"
            try:
                if args.data_dir is not None:
                    path = args.data_dir / f"{symbol}_{timeframe}.csv"
                    frame = load_frame(path)
                    frames[(symbol, timeframe)] = frame.tail(bars_plan[timeframe])
                    print(
                        f"  {symbol:<7} {timeframe:<4} {len(frames[(symbol, timeframe)]):>5} bars  "
                        f"{frames[(symbol, timeframe)].index[0]} .. "
                        f"{frames[(symbol, timeframe)].index[-1]}  source={path}",
                        flush=True,
                    )
                else:
                    frames[(symbol, timeframe)] = _fetch_frame(
                        symbol, timeframe, bars_plan[timeframe]
                    )
            except Exception as exc:  # pragma: no cover - live environment
                errors[key] = str(exc)
                print(f"  {symbol:<7} {timeframe:<4} FAILED: {exc}", flush=True)
            time.sleep(0.4)

    realities = {}
    if args.broker_reality:
        from backend.research.ctrader_backtest_reality import load_broker_realities

        try:
            realities = load_broker_realities(adapter, symbols)
        except Exception as exc:
            print(f"Broker reality unavailable: {exc}", file=sys.stderr)
            return 1

    # Isolated triangle/hammer arms carry their own setup gate (setup_scoring),
    # which replaces the generic confluence thresholds end to end.
    config = EngineConfig(
        multi_agent_enabled=True, kill_switch=False, jev_veto_policy=args.jev_veto_policy
    )
    position_profile = (
        {"position_caps": "production"}
        if args.keep_position_caps
        else remove_position_caps(config, agents)
    )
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
    pattern_suffix = f":{args.day_trader_pattern}" if args.day_trader_pattern else ""
    family_id = args.family or f"exploratory:pipeline:{'+'.join(sorted(agents))}:{primary.lower()}{pattern_suffix}"
    if args.step is not None and args.step != 1:
        print("note: --step is ignored; the kernel evaluates every closed primary bar.", file=sys.stderr)
    if args.enforce_kill_switch:
        config.kill_switch = True
    results: dict[str, Any] = {}
    for symbol in symbols:
        run_key = symbol
        proposal_counts: dict[str, int] = {}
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
                agents_factory=lambda: trace_agents(
                    [
                        DayTraderAgent(setup_filter=args.day_trader_pattern, max_cost_r=args.max_cost_r)
                        if agent == "day_trader" and args.day_trader_pattern
                        else AGENT_FACTORY[agent]()
                        for agent in agents
                    ],
                    proposal_counts,
                ),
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
                    "model_min_quality": args.model_min_quality,
                    "jev_veto_policy": args.jev_veto_policy,
                    "position_profile": position_profile,
                    "loss_streak_limit": args.loss_streak_limit,
                    "day_trader_pattern": args.day_trader_pattern,
                    "max_cost_r": args.max_cost_r,
                    "setup_gate": args.day_trader_pattern in {"triangle", "hammer"},
                    "cost_model": cost_model.to_dict(),
                },
                proposal_counts=proposal_counts,
                instrument_realities=realities,
                require_broker_reality=args.broker_reality,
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
        "data_dir": str(args.data_dir.resolve()) if args.data_dir is not None else None,
        "timeframes": needed_timeframes,
        "jev_mode": args.jev_mode,
        "model_min_quality": args.model_min_quality,
        "jev_veto_policy": args.jev_veto_policy,
        "position_profile": position_profile,
        "broker_reality_applied": args.broker_reality,
        "broker_contracts": {
            symbol: {"min_lots": reality.min_lots, "step_lots": reality.step_lots,
                     "leverage": reality.leverage, "currency": reality.account_currency,
                     "source": reality.source}
            for symbol, reality in realities.items()
        },
        "model_usage": model_usage,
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

    print("\n" + summary_table(payload))
    if args.jev_mode != "deterministic":
        print(f"External model usage: {model_usage}")
    for result in results.values():
        if "error" in result:
            continue
        detail = agent_table(result)
        if detail:
            print(f"\n{result['symbol']} per-agent:")
            print(detail)
        arms = arms_table(result)
        if arms:
            print(f"\n{result['symbol']} paired arms (counterfactual, same proposals):")
            print(arms)
    if str(args.output) != "-":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote {args.output}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
