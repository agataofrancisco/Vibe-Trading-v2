"""Trial-ledger CLI: import historical runs, list families, report selection bias.

Usage (from the repository root)::

    python scripts/research_ledger.py import-history
    python scripts/research_ledger.py list
    python scripts/research_ledger.py report exploratory:run_backtest_real
    python scripts/research_ledger.py register my_thesis "London breakout continuation, XAUUSD M15"

The ledger lives in ``docs/research/ledger`` (override with ``--ledger-dir`` or
``TRIAL_LEDGER_DIR``).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.research.family_report import family_report  # noqa: E402
from backend.research.historical_import import import_history  # noqa: E402
from backend.research.trial_ledger import TrialLedger  # noqa: E402


def _fmt(value, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def cmd_list(ledger: TrialLedger) -> int:
    trials = ledger.trials()
    by_family = Counter(t.family_id for t in trials if t.counts)
    if not by_family:
        print("ledger is empty")
        return 0
    print(f"{'family':60} {'N':>5}  {'DSR(best)':>9}  exhausted")
    for family, _ in sorted(by_family.items()):
        report = family_report(ledger, family)
        dsr = (report.get("dsr") or {}).get("dsr")
        print(f"{family:60} {report['n_trials']:>5}  {_fmt(dsr):>9}  {report['search_exhausted']}")
    return 0


def cmd_report(ledger: TrialLedger, family: str, as_json: bool) -> int:
    report = family_report(ledger, family)
    if as_json:
        print(json.dumps(report, indent=2, default=str))
        return 0
    dsr = report.get("dsr") or {}
    pbo = report.get("pbo") or {}
    print(f"Family            : {family}{'  (exploratory: never promotable)' if report['exploratory'] else ''}")
    print(f"Trials (N)        : {report['n_trials']}  (recorded {report['n_recorded']}, "
          f"leakage {report['n_invalid_leakage']})")
    print(f"Selected candidate: {report['selected_candidate']}")
    print(f"Sharpe (per trade): {_fmt(dsr.get('sharpe'))} over {dsr.get('n_obs', 0)} trades")
    print(f"Deflation bar     : {_fmt(dsr.get('threshold'))}  (expected best Sharpe of {report['n_trials']} "
          "unskilled trials)")
    print(f"PSR / DSR         : {_fmt(dsr.get('psr'))} / {_fmt(dsr.get('dsr'))}  -> "
          f"{'PASS' if report['dsr_passed'] else 'FAIL'} (needs >= 0.95)")
    print(f"PBO               : {_fmt(pbo.get('pbo'))}  {pbo.get('reason') or ''}")
    print(f"Search exhausted  : {report['search_exhausted']}")
    if report["evaporation"]:
        print("Evaporation (trial: best Sharpe vs bar):")
        for point in report["evaporation"]:
            mark = "  <- bar overtakes" if point["threshold"] >= point["best_sharpe"] else ""
            print(f"  {point['trial']:>4}: {point['best_sharpe']:+.3f} vs {point['threshold']:.3f}{mark}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ledger-dir", default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("import-history", help="Record docs/research/*.json runs as historical trials (idempotent)")
    sub.add_parser("list", help="Families with their search size and best DSR")
    report = sub.add_parser("report", help="Selection-bias report of one family")
    report.add_argument("family")
    report.add_argument("--json", action="store_true")
    register = sub.add_parser("register", help="Pre-register a hypothesis family (before any trial)")
    register.add_argument("family")
    register.add_argument("hypothesis")
    args = parser.parse_args(argv)

    ledger = TrialLedger(args.ledger_dir)
    if args.command == "import-history":
        counts = import_history(ledger)
        for family, n in sorted(counts.items()):
            print(f"imported {n:>3}  {family}")
        print(f"total imported: {sum(counts.values())} (already present runs are skipped)")
        return 0
    if args.command == "list":
        return cmd_list(ledger)
    if args.command == "report":
        return cmd_report(ledger, args.family, args.json)
    ledger.register_family(args.family, args.hypothesis)
    print(f"registered {args.family}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
