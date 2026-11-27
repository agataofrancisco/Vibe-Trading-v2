"""Execute the adversarial battery and G0 checks, recording EXECUTED evidence.

Every record is produced by ``EvidenceRegistry.run_and_record``: the command is
actually run, its output log is hashed, and the status is derived from the exit
code (skips → NOT_RUN). Nothing is declared by hand.

Usage:

    python scripts/run_battery_evidence.py            # battery + G0 checks
    python scripts/run_battery_evidence.py --tasks    # also the task evidence map

The full test suite (G0 ``full_test_suite``) is slow and is only run with
``--full-suite``; otherwise it stays NOT_RUN.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.evidence.registry import load_registry  # noqa: E402

EC = "enforce-production-engineering-contract"
BATTERY_DIR = Path("backend/tests/adversarial")
PY = sys.executable
PYTEST = [PY, "-m", "pytest", "-p", "no:cacheprovider", "-W", "ignore", "-rs"]

# Task id -> pytest targets proving it (only tasks whose code is on the active path).
TASK_EVIDENCE: dict[str, list[str]] = {
    "engineering-contract#0.1": ["backend/tests/test_evidence_and_gates.py"],
    "engineering-contract#0.3": ["backend/tests/test_evidence_and_gates.py"],
    "engineering-contract#0.4": ["backend/tests/adversarial/test_t016.py"],
    "engineering-contract#0.6": ["backend/tests/adversarial/test_t004.py"],
    "adversarial-test-battery#1.2": [
        "backend/tests/adversarial/test_t001.py",
        "backend/tests/adversarial/test_t002.py",
        "backend/tests/adversarial/test_t019.py",
    ],
    "adversarial-test-battery#1.3": [
        "backend/tests/adversarial/test_t003.py",
        "backend/tests/adversarial/test_t009.py",
        "backend/tests/adversarial/test_t012.py",
        "backend/tests/adversarial/test_t014.py",
    ],
    "adversarial-test-battery#1.5": ["backend/tests/adversarial/test_t006.py"],
    "adversarial-test-battery#1.6": [
        "backend/tests/adversarial/test_t007.py",
        "backend/tests/adversarial/test_t008.py",
        "backend/tests/adversarial/test_t018.py",
    ],
    "adversarial-test-battery#1.8": [
        "backend/tests/adversarial/test_t015.py",
        "backend/tests/adversarial/test_t016.py",
    ],
    "production-gate-enforcement#4.1": ["backend/tests/test_evidence_and_gates.py"],
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", action="store_true", help="Also record the task evidence map.")
    parser.add_argument("--full-suite", action="store_true", help="Also run the full backend suite (slow).")
    args = parser.parse_args(argv)

    registry = load_registry()
    out: list[tuple[str, str, str]] = []

    for test in sorted(BATTERY_DIR.glob("test_t[0-9][0-9][0-9].py")):
        tid = test.stem.replace("test_t", "T")
        rec = registry.run_and_record(
            requirement_ref=f"{EC}/adversarial-test-battery#{tid}",
            test_ids=[tid],
            argv=[*PYTEST, str(test).replace("\\", "/")],
        )
        out.append((rec.requirement_ref, rec.status, rec.evidence_id))

    checks = {
        "check_contract": [PY, "scripts/check_contract.py"],
        "check_task_evidence": [PY, "scripts/check_task_evidence.py"],
        "openspec_strict": [shutil.which("openspec") or "openspec", "validate", EC, "--strict"],
    }
    if args.full_suite:
        checks["full_test_suite"] = [*PYTEST, "backend/tests"]
    for name, cmd in checks.items():
        try:
            rec = registry.run_and_record(
                requirement_ref=f"{EC}/engineering-contract#{name}", test_ids=[], argv=cmd
            )
        except FileNotFoundError as exc:
            rec = registry.append(
                requirement_ref=f"{EC}/engineering-contract#{name}",
                test_ids=[],
                command=" ".join(cmd),
                status="BLOCKED",
                blocker=f"command not available: {exc}",
            )
        out.append((rec.requirement_ref, rec.status, rec.evidence_id))

    if args.tasks:
        for ref, targets in TASK_EVIDENCE.items():
            rec = registry.run_and_record(
                requirement_ref=f"{EC}/{ref}", test_ids=[], argv=[*PYTEST, *targets]
            )
            out.append((rec.requirement_ref, rec.status, rec.evidence_id))

    for ref, status, eid in out:
        print(f"{status:22} {eid}  {ref}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
