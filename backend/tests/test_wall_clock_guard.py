"""Production code reads "now" only through ``backend.core.clock`` (injected-clock-causal-access).

``wall_clock_allowlist.txt`` lists the legacy files that still call the wall
clock directly. The list can only shrink:

* a file outside the list that calls ``datetime.now()`` (etc.) fails;
* a listed file that no longer calls it fails too, so it gets removed from the list.

Durations measured with ``time.monotonic()`` / ``time.perf_counter()`` are fine.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
ALLOWLIST = Path(__file__).with_name("wall_clock_allowlist.txt")
CLOCK_MODULE = "backend/core/clock.py"
# Code paths that must stay clean: agents decide, core supplies time and data.
MUST_BE_CLEAN = ("backend/agents/", "backend/core/", "backend/domain/")

_CLOCK_ATTRS = {"now", "utcnow", "today"}
_CLOCK_OWNERS = {"datetime", "date", "Timestamp"}


def wall_clock_calls(source: str) -> list[int]:
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        attr, base = node.func.attr, node.func.value
        owner = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else None
        if (attr in _CLOCK_ATTRS and owner in _CLOCK_OWNERS) or (attr == "time" and owner == "time"):
            lines.append(node.lineno)
    return lines


def _offenders() -> dict[str, list[int]]:
    found = {}
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith("backend/tests/") or rel == CLOCK_MODULE:
            continue
        calls = wall_clock_calls(path.read_text(encoding="utf-8"))
        if calls:
            found[rel] = calls
    return found


def _allowlist() -> set[str]:
    return {
        line.strip()
        for line in ALLOWLIST.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }


def test_detector_catches_wall_clock_forms():
    src = (
        "import time\nimport pandas as pd\nfrom datetime import datetime, date\n"
        "a = datetime.now()\nb = datetime.utcnow()\nc = date.today()\nd = time.time()\n"
        "e = pd.Timestamp.now()\nf = time.monotonic()\n"
    )
    assert wall_clock_calls(src) == [4, 5, 6, 7, 8]


def test_no_new_wall_clock_reads():
    new = {f: lines for f, lines in _offenders().items() if f not in _allowlist()}
    assert not new, (
        "These files read the wall clock directly. Receive a backend.core.clock.Clock "
        f"(or call utcnow_naive()) instead: {new}"
    )


def test_allowlist_only_shrinks():
    stale = sorted(_allowlist() - set(_offenders()))
    assert not stale, f"Remove migrated files from {ALLOWLIST.name}: {stale}"


def test_decision_path_is_clean():
    dirty = [f for f in _allowlist() if f.startswith(MUST_BE_CLEAN)]
    assert not dirty, f"agents/core/domain must not read the wall clock: {dirty}"
