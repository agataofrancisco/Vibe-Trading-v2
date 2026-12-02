from __future__ import annotations

"""Real-data multi-agent walk-forward backtest on cTrader history.

Connects to the configured cTrader Open API host (Demo by default), fetches
historical trendbars, and runs the same walk-forward harness used by
``scripts/replay_multi_agent_walk_forward.py``. This script is read-only: it
never places, modifies, or closes orders.

Usage:
    python scripts/backtest_multi_agent_ctrader.py
    python scripts/backtest_multi_agent_ctrader.py --symbols XAUUSD,EURUSD --folds 3
    python scripts/backtest_multi_agent_ctrader.py --bars 4000 --output docs/research/ctrader.json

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
        # .env values may be quoted.  Keep the loader compatible with the
        # standard KEY="value" form; retaining the quotes breaks paths such as
        # TRADEAGENT_DB_PATH on Windows before the read-only replay starts.
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key and os.environ.get(key) is None:
            os.environ[key] = value


# Must run before importing backend.ctrader_client, which reads credentials and
# the account id at import time.
_load_env_file()

import backend.ctrader_client as ctd  # noqa: E402
from backend.adapters.ctrader import adapter  # noqa: E402
from backend.agents.day_trader import DayTraderAgent  # noqa: E402
from backend.agents.scalper import ScalperAgent  # noqa: E402
from backend.agents.swing import SwingAgent  # noqa: E402
from backend.agents.walk_forward import replay_agent_walk_forward  # noqa: E402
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
# Steps are aligned with each agent's cooldown so the replay does not evaluate
# dozens of redundant snapshots between two possible proposals.
AGENT_STEP: dict[str, int] = {
    "scalper": 5,
    "day_trader": 2,
    "swing": 6,
}
AGENT_FACTORY = {
    "scalper": ScalperAgent,
    "day_trader": DayTraderAgent,
    "swing": SwingAgent,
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
        if ctd.is_connected() and ctd.is_authorized() and ctd.is_symbol_metadata_ready():
            print(
                f"Connected. {len(ctd.symbol_name_to_id)} complete symbol contracts loaded.",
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


def _summary(payload: dict[str, Any]) -> str:
    lines = [
        "dataset: cTrader demo historical trendbars (gross R; no commission/slippage/swap)",
        "",
        "symbol     agent       proposals  resolved  unresolved  win_rate  expectancy_r  profit_factor  max_dd_r  baseline_exp_r  delta_exp_r",
        "---------  ----------  ---------  --------  ----------  --------  ------------  -------------  --------  --------------  -----------",
    ]
    for key, result in payload["results"].items():
        if "error" in result:
            lines.append(f"{key:<9}  ERROR: {result['error']}")
            continue
        symbol = result["symbol"]
        agent = result["agent"]
        m = result["metrics"]
        b = result["baseline"]
        c = result["comparison"]
        pf = m.get("profit_factor")
        lines.append(
            f"{symbol:<9}  {agent:<10}  {m['proposals']:>9}  {m['resolved']:>8}  "
            f"{m['unresolved']:>10}  {m['win_rate']:>8.3f}  {m['expectancy_r']:>12.3f}  "
            f"{(pf if pf is not None else float('nan')):>13.3f}  "
            f"{m['max_drawdown_r']:>8.1f}  "
            f"{b['expectancy_r']:>14.3f}  {c['expectancy_r']:>11.3f}"
        )
    if payload.get("errors"):
        lines.append("")
        lines.append("Fetch/run errors:")
        for key, message in payload["errors"].items():
            lines.append(f"  {key}: {message}")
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
        default="scalper,day_trader,swing",
        help="Comma-separated agents (default: all three).",
    )
    parser.add_argument("--folds", type=int, default=3, help="Forward test folds.")
    parser.add_argument(
        "--bars",
        type=int,
        default=None,
        help="Base bars for M1..H4 (default: per-timeframe plan).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/research/multi_agent_ctrader_walk_forward.json"),
        help="JSON output path. Use '-' to skip writing.",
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

    bars_plan = _bars_plan(args.bars)
    needed_timeframes = sorted(
        {tf for agent in agents for tf in AGENT_FRAMES[agent]},
        key=lambda tf: list(DEFAULT_BARS).index(tf),
    )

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

    config = EngineConfig(multi_agent_enabled=True)
    results: dict[str, Any] = {}
    for symbol in symbols:
        for agent_key in agents:
            run_key = f"{symbol}:{agent_key}"
            required = AGENT_FRAMES[agent_key]
            missing = [
                tf for tf in required if (symbol, tf) not in frames
            ]
            if missing:
                errors[run_key] = f"missing timeframes: {', '.join(missing)}"
                results[run_key] = {"error": errors[run_key]}
                continue
            agent_frames = {tf: frames[(symbol, tf)] for tf in required}
            print(f"\nBacktesting {symbol} / {agent_key} ...", flush=True)
            try:
                result = replay_agent_walk_forward(
                    AGENT_FACTORY[agent_key](),
                    symbol,
                    agent_frames,
                    config,
                    primary_timeframe=AGENT_PRIMARY[agent_key],
                    folds=args.folds,
                    step=AGENT_STEP[agent_key],
                    spread_bps=1.0,
                    min_train_bars=100,
                    min_test_bars=30,
                )
                results[run_key] = result.to_dict()
            except Exception as exc:  # pragma: no cover - live environment
                errors[run_key] = str(exc)
                results[run_key] = {"error": str(exc)}
                print(f"  FAILED: {exc}", flush=True)

    payload = {
        "dataset": "ctrader_demo_history" if (os.environ.get("CTRADER_HOST_TYPE") or "demo").lower() == "demo" else "ctrader_live_history",
        "host_type": (os.environ.get("CTRADER_HOST_TYPE") or "demo").lower(),
        "fetched_at": datetime.now(UTC).isoformat(),
        "symbols": symbols,
        "agents": agents,
        "folds": args.folds,
        "bars_requested": bars_plan,
        "timeframes": needed_timeframes,
        "cost_model": "gross R; no spread, commission, slippage or swap",
        "same_bar_policy": "stop loss wins when a bar touches both stop and target",
        "results": results,
        "errors": errors,
    }

    print("\n" + _summary(payload))
    if str(args.output) != "-":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
