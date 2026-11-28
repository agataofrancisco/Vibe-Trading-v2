"""Run the pre-registered G3 protocol (docs/production-readiness/02-quant-protocol.md) through the ledger.

Every replay goes through ``evaluate_candidate`` into the pre-registered family
``g3_protocol_v1`` (registered here from the protocol's hypothesis if missing).
By default the final holdout is **not** evaluated: the protocol keeps it
untouched until the operator's decision, and looking at it is a one-way door.

Usage (from the repository root)::

    python scripts/run_quant_protocol.py                       # development windows only
    python scripts/run_quant_protocol.py --symbols XAUUSD
    python scripts/run_quant_protocol.py --evaluate-holdout    # the one-time G3 decision run

Arms: A (agents, no Jev gate) and B (agents + deterministic Jev scorer) run
offline; C-H need external model clients and are reported BLOCKED.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.pop("DATABASE_URL", None)  # never touch a remote Jev store from a backtest

from backend.agents.quant_evaluation import QuantEvaluator  # noqa: E402
from backend.agents.replay_state import CostModel  # noqa: E402
from backend.core.clock import SYSTEM_CLOCK  # noqa: E402
from backend.domain.models import EngineConfig  # noqa: E402
from backend.research.family_report import family_report  # noqa: E402
from backend.research.trial_ledger import TrialLedger  # noqa: E402
from backend.run_backtest_real import load_symbol_frames  # noqa: E402

FAMILY = "g3_protocol_v1"
HYPOTHESIS = (
    "02-quant-protocol.md (26/11/2026): the deterministic pipeline (agents -> local score -> Risk Gate) "
    "with realistic costs yields positive net out-of-sample expectancy on XAUUSD, EURUSD and GBPUSD; "
    "external Jev and DeepSeek are promoted only with measurable incremental value."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--symbols", default="XAUUSD,EURUSD,GBPUSD")
    parser.add_argument("--data-dir", default="data/ctrader_history")
    parser.add_argument("--primary-group", default="B", help="Arm the verdict is about (default B: runs offline)")
    parser.add_argument(
        "--evaluate-holdout", action="store_true", help="One-time G3 decision run (consumes the holdout)"
    )
    parser.add_argument("--report", default=None, help="JSON report path (default docs/research/<family>_<date>.json)")
    parser.add_argument("--ledger-dir", default=None)
    args = parser.parse_args(argv)

    ledger = TrialLedger(args.ledger_dir)
    if not ledger.family_state(FAMILY)["preregistered"]:
        ledger.register_family(FAMILY, HYPOTHESIS)
        print(f"registered {FAMILY}")

    # Research profile: production thresholds, but the global kill switch off so the
    # sample is not truncated (the protocol's stated research setting).
    config = EngineConfig(multi_agent_enabled=True, kill_switch=False)
    cost = CostModel(spread_bps=1.0, commission_bps=0.5, slippage_bps=0.5, adverse_stop_gap=True)
    report: dict = {"family": FAMILY, "evaluate_holdout": args.evaluate_holdout, "symbols": {}}

    for symbol in [s.strip().upper() for s in args.symbols.split(",") if s.strip()]:
        frames = load_symbol_frames(Path(args.data_dir), symbol)
        frames = {
            tf: df.tz_convert(None) if getattr(df.index, "tz", None) is not None else df
            for tf, df in frames.items()
        }
        if "M15" not in frames:
            print(f"[skip] {symbol}: no M15 data")
            continue
        print(f"[run] {symbol}: " + ", ".join(f"{tf}={len(df)}" for tf, df in frames.items()), flush=True)
        evaluator = QuantEvaluator(
            config=config,
            data_loader=lambda s, tf, frames=frames: frames[tf],
            symbols=[symbol],
            timeframes=list(frames),
            cost_model=cost,
            starting_equity=10.0,
            min_sample_size=300,
            ledger=ledger,
            family_id=FAMILY,
            primary_group=args.primary_group,
            primary_timeframe="M15",
            include_holdout=args.evaluate_holdout,
        )
        result = evaluator.evaluate({symbol: frames})
        report["symbols"][symbol] = {
            "folds": {gid: g["folds"] for gid, g in result["groups"].items()},
            "aggregate": {gid: g["aggregate"] for gid, g in result["groups"].items()},
            "verdict": {k: v for k, v in result["verdict"].items() if k != "family_report"},
            "manifest": result["manifest"],
        }

    report["family_report"] = family_report(ledger, FAMILY)
    path = Path(args.report or f"docs/research/{FAMILY}_{SYSTEM_CLOCK.now().date().isoformat()}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")

    fam = report["family_report"]
    dsr = (fam.get("dsr") or {}).get("dsr")
    print(f"\nfamily {FAMILY}: N={fam['n_trials']}  DSR(best)={dsr}  PBO={(fam.get('pbo') or {}).get('pbo')}")
    for symbol, info in report["symbols"].items():
        print(f"  {symbol}: verdict={info['verdict']['verdict_state']}")
        for c in info["verdict"]["criteria"]:
            print(f"    {c['id']} {c['name']:<40} {c.get('state'):<22} value={c.get('value')}")
    print(f"report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
