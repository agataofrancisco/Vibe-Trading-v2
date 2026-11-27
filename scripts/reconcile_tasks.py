"""Reconcile tasks.md files across all open changes.

Converts every checked task (``- [x]``) that lacks a valid ``evidence_id``
bound to the current commit into ``- [ ]`` with a note about the existing code
and what is missing. Tasks with a valid evidence_id are left untouched.

This implements task 0.7 of enforce-production-engineering-contract.

Usage:

    python scripts/reconcile_tasks.py [--apply]

Without --apply, runs in dry-run mode and reports what would change.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

try:
    from backend.evidence.registry import load_registry
except ImportError:  # pragma: no cover
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from backend.evidence.registry import load_registry  # noqa: E402

CHANGES_ROOT = Path("openspec/changes")
TASK_RE = re.compile(r"^(\s*-\s\[)x(\](.*))$")
EVIDENCE_ID_RE = re.compile(r"evidence_id\s*=\s*([A-Za-z0-9_-]+)")


def _has_valid_evidence(line: str, registry_records: dict, current_commit: str) -> bool:
    m = EVIDENCE_ID_RE.search(line)
    if not m:
        return False
    eid = m.group(1)
    rec = registry_records.get(eid)
    return rec is not None and rec.commit == current_commit


def reconcile_change(change_dir: Path, registry_records: dict, current_commit: str, apply: bool) -> list[str]:
    tasks_path = change_dir / "tasks.md"
    if not tasks_path.exists():
        return []

    change_name = change_dir.name
    lines = tasks_path.read_text(encoding="utf-8").splitlines(keepends=True)
    changes: list[str] = []
    new_lines: list[str] = []

    for line in lines:
        m = TASK_RE.match(line.rstrip("\n"))
        if m and not _has_valid_evidence(line, registry_records, current_commit):
            indent, after = m.group(1), m.group(2)
            # Build a note about existing code / what's missing.
            note = " — sem evidência reproduzível; código existente pode estar parcial. Concluir com evidence_id."
            new_line = f"{indent} ]{after}{note}\n"
            changes.append(f"{change_name}/tasks.md: unchecked line (no evidence_id)")
            new_lines.append(new_line)
        else:
            new_lines.append(line)

    if changes and apply:
        tasks_path.write_text("".join(new_lines), encoding="utf-8")

    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconcile tasks.md files across open changes.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply changes to tasks.md files (default: dry-run).",
    )
    args = parser.parse_args()

    registry = load_registry()
    registry_records = {r.evidence_id: r for r in registry.all_records()}
    current_commit = registry._current_commit()

    if not CHANGES_ROOT.exists():
        print(f"Changes root not found: {CHANGES_ROOT}", file=sys.stderr)
        return 1

    total_changes: list[str] = []
    for change_dir in sorted(CHANGES_ROOT.iterdir()):
        if not change_dir.is_dir():
            continue
        changes = reconcile_change(change_dir, registry_records, current_commit, args.apply)
        total_changes.extend(changes)

    mode = "applied" if args.apply else "dry-run"
    print(f"reconcile_tasks ({mode}): {len(total_changes)} task(s) without valid evidence_id")
    if not args.apply:
        print("Re-run with --apply to convert them to [ ] with notes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
