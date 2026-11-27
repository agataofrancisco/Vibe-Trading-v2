"""Sequential production gates G0–G6 (Wave 4.1).

Evaluates gates strictly in order from the evidence registry for the current
commit and composite version. A gate MUST NOT be PASS if any previous gate is
not PASS. Verdicts are computed machine-readably from evidence only — never
from task counts, code existence, or agent declarations.

Usage:

    python scripts/evaluate_gates.py [commit] [composite_version]

Exit codes:
    0 - all gates evaluated (may include FAIL/BLOCKED)
    1 - error
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

try:  # pragma: no cover - path bootstrap for direct execution
    from backend.evidence.registry import (
        EvidenceRegistry,
        NON_PASS_STATUSES,
        load_registry,
    )
except ImportError:  # pragma: no cover
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from backend.evidence.registry import (  # noqa: E402
        EvidenceRegistry,
        NON_PASS_STATUSES,
        load_registry,
    )

DOSSIER_DIR = Path("docs/production-readiness/dossiers")

# Gate → list of requirement_refs that must each have an EXECUTED PASS record.
# Mapped from the spec `production-gate-enforcement` (Sequential gate definitions).
_EC = "enforce-production-engineering-contract"
_BAT = f"{_EC}/adversarial-test-battery#"
_Q = f"{_EC}/statistical-edge-protocol#"

GATE_REQUIREMENTS: dict[str, list[str]] = {
    "G0": [
        f"{_EC}/engineering-contract#check_contract",
        f"{_EC}/engineering-contract#check_task_evidence",
        f"{_EC}/engineering-contract#openspec_strict",
        f"{_EC}/engineering-contract#full_test_suite",
    ],
    "G1": [_BAT + t for t in ("T001", "T002", "T019", "T010", "T011", "T020")],
    "G2": [
        _BAT + t
        for t in (
            "T003", "T004", "T005", "T006", "T007", "T008",
            "T009", "T012", "T013", "T014", "T018",
        )
    ]
    + [f"{_EC}/engineering-contract#real_ctrader_readonly_data"],
    "G3": [_Q + f"Q{i}" for i in range(1, 13)]
    + [_BAT + t for t in ("T015", "T016", "T017")],
    "G4": [f"{_EC}/production-gate-enforcement#G4_shadow_demo"],
    "G5": [f"{_EC}/production-gate-enforcement#G5_release"],
    "G6": [f"{_EC}/production-gate-enforcement#G6_human_approval"],
}

# Gates from which evidence taken over a dirty worktree is not accepted.
CLEAN_TREE_GATES = {"G3", "G4", "G5", "G6"}

GATE_ORDER = ["G0", "G1", "G2", "G3", "G4", "G5", "G6"]

GATE_NAMES = {
    "G0": "Repository Integrity",
    "G1": "Quantitative Correctness",
    "G2": "Operational Safety",
    "G3": "Statistical Trading Edge",
    "G4": "Shadow & Demo Validation",
    "G5": "Production Release",
    "G6": "Live Eligibility",
}


def _aggregate(statuses: list[str]) -> str:
    """Aggregate per-requirement statuses into a single gate verdict."""
    if not statuses:
        return "NOT_RUN"
    if "FAIL" in statuses:
        return "FAIL"
    for s in ("BLOCKED", "INSUFFICIENT_EVIDENCE", "NOT_RUN"):
        if s in statuses:
            return s
    return "PASS"


def _requirement_status(
    registry: EvidenceRegistry, req: str, commit: str, gate: str
) -> tuple[str, object | None, str | None]:
    """Status of one requirement: latest record for this commit, else NOT_RUN.

    A PASS counts only if it was executed (exit code + output log). Dirty
    worktree evidence is downgraded for gates in ``CLEAN_TREE_GATES``.
    """
    recs = [
        r
        for r in registry.records_for_requirement(req)
        if registry.code_unchanged_since(r.commit, commit)
    ]
    if not recs:
        return "NOT_RUN", None, "NO_EVIDENCE"
    rec = recs[-1]
    status = rec.status
    note = None
    if status == "PASS" and not getattr(rec, "executed", False):
        status, note = "NOT_RUN", "DECLARED_NOT_EXECUTED"
    elif status == "PASS" and gate in CLEAN_TREE_GATES and rec.is_dirty():
        status, note = "INSUFFICIENT_EVIDENCE", "DIRTY_WORKTREE"
    return status, rec, note


def evaluate_gates(
    registry: EvidenceRegistry,
    commit: str | None = None,
    composite_version: str | None = None,
) -> dict[str, dict]:
    """Evaluate all gates G0–G6 in strict sequence.

    Every listed requirement must have its own executed PASS record for the
    commit; a missing requirement is NOT_RUN (never silently ignored).
    """
    if commit is None:
        commit = registry._current_commit()

    results: dict[str, dict] = {}
    previous_passed = True

    for gate in GATE_ORDER:
        reqs = GATE_REQUIREMENTS.get(gate, [])
        rows: list[dict] = []
        for req in reqs:
            status, rec, note = _requirement_status(registry, req, commit, gate)
            rows.append(
                {
                    "ref": req,
                    "status": status,
                    "evidence_id": getattr(rec, "evidence_id", None),
                    "blocker": getattr(rec, "blocker", None),
                    "note": note,
                }
            )

        verdict = _aggregate([r["status"] for r in rows])
        blocked_reason: str | None = None
        if not previous_passed:
            verdict = "BLOCKED"
            blocked_reason = "PREVIOUS_GATE_NOT_PASSED"
        if verdict != "PASS":
            previous_passed = False

        results[gate] = {
            "name": GATE_NAMES[gate],
            "verdict": verdict,
            "commit": commit,
            "composite_version": composite_version,
            "requirements": rows,
            "blocked_reason": blocked_reason,
        }

    return results


def generate_dossier(
    results: dict[str, dict],
    commit: str,
    composite_version: str | None,
) -> dict:
    """Build an immutable gate dossier."""
    gate_verdicts = {g: v["verdict"] for g, v in results.items()}
    overall = "PASS" if all(v == "PASS" for v in gate_verdicts.values()) else "BLOCKED"
    failing = [g for g, v in gate_verdicts.items() if v != "PASS"]

    dossier = {
        "dossier_version": "1.0",
        "commit": commit,
        "composite_version": composite_version,
        "generated_at": __import__("datetime").datetime.now(__import__("datetime").UTC).isoformat(),
        "overall": overall,
        "failing_gates": failing,
        "gates": results,
    }
    return dossier


def main(argv: list[str] | None = None) -> int:
    parser = __import__("argparse").ArgumentParser(
        description="Evaluate sequential production gates G0–G6 from evidence."
    )
    parser.add_argument("commit", nargs="?", default=None, help="Git commit (default: HEAD).")
    parser.add_argument(
        "--composite-version",
        default=None,
        help="Composite version (strategy+model+policy).",
    )
    parser.add_argument(
        "--dossier-dir",
        default=str(DOSSIER_DIR),
        help=f"Dossier output directory (default: {DOSSIER_DIR}).",
    )
    args = parser.parse_args(argv)

    registry = load_registry()
    results = evaluate_gates(registry, commit=args.commit, composite_version=args.composite_version)
    commit = args.commit or registry._current_commit()

    dossier = generate_dossier(results, commit, args.composite_version)

    # Print summary.
    print(f"Gate evaluation for commit {commit[:8] if commit != 'unknown' else commit}")
    print(f"Composite version: {args.composite_version or '(none)'}")
    print()
    for gate in GATE_ORDER:
        r = results[gate]
        print(f"  {gate} ({r['name']}): {r['verdict']}")
        if r["blocked_reason"]:
            print(f"    blocked: {r['blocked_reason']}")
        for req in r["requirements"]:
            note = f" [{req['note']}]" if req.get("note") else ""
            print(f"    - {req['ref']}: {req['status']} ({req['evidence_id']}){note}")

    # Write dossier.
    dossier_path = Path(args.dossier_dir)
    dossier_path.mkdir(parents=True, exist_ok=True)
    safe_commit = commit.replace("/", "_") if commit != "unknown" else "unknown"
    out_file = dossier_path / f"gate_dossier_{safe_commit}.json"
    out_file.write_text(json.dumps(dossier, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nDossier written to: {out_file}")

    overall = dossier["overall"]
    print(f"Overall: {overall}")
    return 0 if overall == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
