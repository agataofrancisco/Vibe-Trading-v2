from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# cTrader's client reads these at import time. This harness is offline and never
# calls the broker; the values only keep module import side effects harmless.
os.environ.setdefault("CTRADER_ACCOUNT_ID", "1")
os.environ.setdefault("CTRADER_HOST_TYPE", "demo")

from backend.agents.day_trader import DayTraderAgent
from backend.agents.scalper import ScalperAgent
from backend.agents.swing import SwingAgent
from backend.agents.walk_forward import replay_agent_walk_forward
from backend.domain.models import EngineConfig
from backend.tests.test_agent_walk_forward import (
    _frames,
    _scalper_walk_forward_frame,
)
from backend.tests.test_agents import (
    _day_trader_snapshot,
    _scalper_snapshot,
    _swing_snapshot,
)


def _datasets() -> list[tuple[Any, str, dict, str]]:
    scalper = _scalper_snapshot(valid=True)
    day_trader = _day_trader_snapshot(valid=True)
    swing = _swing_snapshot()
    return [
        (ScalperAgent(), scalper.symbol, {"M1": _scalper_walk_forward_frame()}, "M1"),
        (DayTraderAgent(), day_trader.symbol, _frames(day_trader, "M15", 6), "M15"),
        (SwingAgent(), swing.symbol, _frames(swing, "H4", 3), "H4"),
    ]


def run(*, folds: int = 2) -> dict[str, Any]:
    config = EngineConfig(multi_agent_enabled=True)
    results: dict[str, Any] = {}
    for agent, symbol, frames, primary in _datasets():
        result = replay_agent_walk_forward(
            agent,
            symbol,
            frames,
            config,
            primary_timeframe=primary,
            folds=folds,
            step=1,
            spread_bps=1.0,
            min_train_bars=100,
            min_test_bars=30,
        )
        results[agent.key] = result.to_dict()
    return {
        "dataset": "deterministic_test_fixtures",
        "cost_model": "gross R; no spread, commission, slippage or swap",
        "same_bar_policy": "stop loss wins when a bar touches both stop and target",
        "folds": folds,
        "results": results,
    }


def _summary(payload: dict[str, Any]) -> str:
    lines = [
        "agent       proposals  resolved  win_rate  expectancy_r  profit_factor  baseline_expectancy  delta",
        "----------  ---------  --------  --------  ------------  -------------  -------------------  -----",
    ]
    for name, result in payload["results"].items():
        metrics = result["metrics"]
        baseline = result["baseline"]
        comparison = result["comparison"]
        profit_factor = metrics.get("profit_factor")
        baseline_expectancy = baseline.get("expectancy_r")
        lines.append(
            f"{name:<10}  {metrics['proposals']:>9}  {metrics['resolved']:>8}  "
            f"{metrics['win_rate']:>8.3f}  {metrics['expectancy_r']:>12.3f}  "
            f"{(profit_factor if profit_factor is not None else 0.0):>13.3f}  "
            f"{(baseline_expectancy if baseline_expectancy is not None else 0.0):>19.3f}  "
            f"{comparison['expectancy_r'] if comparison['expectancy_r'] is not None else 0.0:>5.3f}"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline multi-agent walk-forward comparison.")
    parser.add_argument("--folds", type=int, default=2, help="Number of forward test folds.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/research/multi_agent_walk_forward.json"),
        help="JSON output path. Use '-' to skip writing a file.",
    )
    args = parser.parse_args()

    payload = run(folds=args.folds)
    print(_summary(payload))
    if str(args.output) != "-":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote {args.output}")


if __name__ == "__main__":
    main()
