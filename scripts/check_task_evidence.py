"""Verify that every checked task in every open change carries a valid evidence_id.

Usage:

    python scripts/check_task_evidence.py [change_dir ...]

If no change directories are given, all directories under
``openspec/changes/`` are checked.

A task line is considered checked when it starts with ``- [x]``. Each checked
task MUST carry an ``evidence_id`` token on its own line (for example
``evidence_id=EV-abcdef123456`` or ``[EV-abcdef123456]``). The evidence id must
be registered in the evidence registry (``backend/evidence/registry.py``) and
bound to the current git commit.

Exit codes:
    0 - all checked tasks carry valid evidence
    1 - at least one violation found
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Allow running both as a script and as a module.
try:  # pragma: no cover - path bootstrap for direct execution
    from backend.evidence.registry import load_registry
except ImportError:  # pragma: no cover
    import os as _os
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from backend.evidence.registry import load_registry  # noqa: E402

CHANGES_ROOT = Path("openspec/changes")
EVIDENCE_ID_RE = re.compile(r"evidence_id\s*=\s*([A-Za-z0-9_-]+)")
BRACKET_ID_RE = re.compile(r"\[(EV-[A-Za-z0-9_-]{6,})\]")
TASK_RE = re.compile(r"^\s*-\s\[(x| )\]\s(.*)$")


def _find_evidence_ids(line: str) -> list[str]:
    ids: list[str] = []
    ids.extend(EVIDENCE_ID_RE.findall(line))
    ids.extend(BRACKET_ID_RE.findall(line))
    # De-duplicate while preserving order.
    seen: set[str] = set()
    result: list[str] = []
    for eid in ids:
        if eid not in seen:
            seen.add(eid)
            result.append(eid)
    return result


def _parse_tasks(path: Path) -> list[tuple[int, str, bool, str]]:
    """Return (line_number, task_text, checked, raw_line)."""
    tasks: list[tuple[int, str, bool, str]] = []
    with open(path, "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            m = TASK_RE.match(line)
            if not m:
                continue
            checked = m.group(1) == "x"
            text = m.group(2)
            tasks.append((lineno, text, checked, line.rstrip("\n")))
    return tasks


def check_change(change_dir: Path, registry) -> list[str]:
    """Return a list of violation messages for one change directory."""
    violations: list[str] = []
    tasks_path = change_dir / "tasks.md"
    if not tasks_path.exists():
        return violations

    change_name = change_dir.name
    registry_records = {r.evidence_id: r for r in registry.all_records()}
    current_commit = registry._current_commit()
    current_snapshot = registry._dirty_snapshot()

    for lineno, text, checked, raw in _parse_tasks(tasks_path):
        if not checked:
            continue
        eids = _find_evidence_ids(raw)
        if not eids:
            violations.append(
                f"{change_name}/tasks.md:{lineno}: checked task without evidence_id: {text}"
            )
            continue
        for eid in eids:
            record = registry_records.get(eid)
            if record is None:
                violations.append(
                    f"{change_name}/tasks.md:{lineno}: evidence_id {eid} not registered in evidence registry"
                )
                continue
            if not registry.code_unchanged_since(record.commit, current_commit):
                violations.append(
                    f"{change_name}/tasks.md:{lineno}: evidence_id {eid} bound to commit {record.commit}; code changed since (current {current_commit})"
                )
                continue
            if record.status != "PASS":
                violations.append(
                    f"{change_name}/tasks.md:{lineno}: evidence_id {eid} has status {record.status}, not PASS"
                )
            elif not getattr(record, "executed", False):
                violations.append(
                    f"{change_name}/tasks.md:{lineno}: evidence_id {eid} was declared, not executed (no exit code/log)"
                )
            elif record.dirty_snapshot_sha256 and record.dirty_snapshot_sha256 != current_snapshot:
                violations.append(
                    f"{change_name}/tasks.md:{lineno}: evidence_id {eid} is stale (worktree changed since it ran)"
                )
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check that checked tasks carry valid evidence_id for the current commit."
    )
    parser.add_argument(
        "change_dirs",
        nargs="*",
        help="Change directories under openspec/changes (default: all).",
    )
    args = parser.parse_args(argv)

    if args.change_dirs:
        change_dirs = [Path(d) for d in args.change_dirs]
    else:
        if not CHANGES_ROOT.exists():
            print(f"Changes root not found: {CHANGES_ROOT}", file=sys.stderr)
            return 1
        change_dirs = sorted(p for p in CHANGES_ROOT.iterdir() if p.is_dir())

    registry = load_registry()
    all_violations: list[str] = []
    for change_dir in change_dirs:
        all_violations.extend(check_change(change_dir, registry))

    if all_violations:
        print(f"check_task_evidence: {len(all_violations)} violation(s) found", file=sys.stderr)
        for v in all_violations:
            print(f"  ! {v}", file=sys.stderr)
        return 1

    print(f"check_task_evidence: OK ({len(change_dirs)} change(s), all checked tasks carry valid evidence)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
