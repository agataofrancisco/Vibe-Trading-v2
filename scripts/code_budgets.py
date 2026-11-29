"""File-size and duplication budgets with a one-way ratchet (architecture-fitness-gates).

* Files: new production files are at most ``MAX_LINES`` lines; files already
  above it may not grow past their recorded size.
* Duplication: blocks of ``WINDOW`` consecutive significant lines that appear
  more than once. Each known duplicated block is recorded by hash; a new one fails.

The baseline only tightens::

    python scripts/code_budgets.py            # report
    python scripts/code_budgets.py --update   # lower sizes / drop fixed duplicates (never loosens)

Checked in CI by ``backend/tests/test_code_budgets.py``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).with_name("code_budgets_baseline.json")
SCAN_DIRS = ("backend", "scripts")
EXCLUDE_PREFIXES = ("backend/tests/", "backend/strategies_generated/")
MAX_LINES = 500
WINDOW = 8
_TRIVIAL = re.compile(r"^[\)\]\}\(,:\s]*$")


def production_files() -> list[Path]:
    files = []
    for base in SCAN_DIRS:
        for path in sorted((ROOT / base).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if not rel.startswith(EXCLUDE_PREFIXES):
                files.append(path)
    return files


def _significant_lines(text: str) -> list[tuple[int, str]]:
    """Code lines only: no blanks, comments, imports, docstrings or bracket-only lines."""
    out = []
    in_docstring = False
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.count('"""') == 1 or line.count("'''") == 1:
            in_docstring = not in_docstring
            continue
        if in_docstring or not line or line.startswith(("#", '"""', "'''", "import ", "from ")):
            continue
        if _TRIVIAL.match(line):
            continue
        out.append((number, re.sub(r"\s+", " ", line)))
    return out


def scan() -> tuple[dict[str, int], dict[str, list[str]]]:
    """(large files -> lines, duplicated block hash -> sorted 'file:line' locations)."""
    sizes: dict[str, int] = {}
    blocks: dict[str, set[str]] = defaultdict(set)
    for path in production_files():
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        n_lines = len(text.splitlines())
        if n_lines > MAX_LINES:
            sizes[rel] = n_lines
        lines = _significant_lines(text)
        for k in range(len(lines) - WINDOW + 1):
            chunk = "\n".join(code for _, code in lines[k : k + WINDOW])
            digest = hashlib.sha1(chunk.encode("utf-8")).hexdigest()[:16]
            blocks[digest].add(f"{rel}:{lines[k][0]}")
    duplicates = {h: sorted(locs) for h, locs in blocks.items() if len(locs) > 1}
    return sizes, duplicates


def load_baseline() -> dict:
    if not BASELINE.is_file():
        return {"max_lines": MAX_LINES, "window": WINDOW, "file_lines": {}, "duplicate_blocks": []}
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def check(sizes: dict[str, int], duplicates: dict[str, list[str]], baseline: dict) -> list[str]:
    problems = []
    allowed = baseline.get("file_lines", {})
    for rel, n_lines in sorted(sizes.items()):
        limit = allowed.get(rel)
        if limit is None:
            problems.append(
                f"{rel}: {n_lines} lines (new files max {MAX_LINES}). Split it into focused modules."
            )
        elif n_lines > limit:
            problems.append(
                f"{rel}: grew to {n_lines} lines (budget {limit}). Put the new code in its own module "
                "instead of growing this file."
            )
    known = set(baseline.get("duplicate_blocks", []))
    for digest, locations in sorted(duplicates.items()):
        if digest not in known:
            problems.append(
                f"new duplicated block ({WINDOW}+ lines) at {', '.join(locations[:4])}: "
                "reuse or extract a shared function instead of copying."
            )
    return problems


def tightened(sizes: dict[str, int], duplicates: dict[str, list[str]], baseline: dict) -> dict:
    """Baseline lowered to the current state; never adds files or duplicates."""
    old_sizes = baseline.get("file_lines", {})
    new_sizes = {rel: min(n, old_sizes[rel]) for rel, n in sizes.items() if rel in old_sizes}
    known = set(baseline.get("duplicate_blocks", []))
    return {
        "max_lines": MAX_LINES,
        "window": WINDOW,
        "file_lines": dict(sorted(new_sizes.items())),
        "duplicate_blocks": sorted(known & set(duplicates)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--update", action="store_true", help="Tighten the baseline (never loosens).")
    args = parser.parse_args(argv)
    sizes, duplicates = scan()
    baseline = load_baseline()
    problems = check(sizes, duplicates, baseline)
    if args.update:
        if problems:
            print("Fix these before tightening the baseline:", *problems, sep="\n  ")
            return 1
        new = tightened(sizes, duplicates, baseline)
        BASELINE.write_text(json.dumps(new, indent=1) + "\n", encoding="utf-8")
        print(f"baseline: {len(new['file_lines'])} large files, {len(new['duplicate_blocks'])} duplicated blocks")
        return 0
    print(f"large files: {len(sizes)} | duplicated blocks: {len(duplicates)}")
    for problem in problems:
        print("  !", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
