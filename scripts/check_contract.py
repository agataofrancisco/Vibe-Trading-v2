"""Detect contract violations in critical paths.

Detects:

* hardcoded success literals: ``passed = True`` or ``cN = True`` / ``PN = True``
  calculation,
* ``TODO``/``placeholder`` markers in critical paths,
* mocks used in production code (not in tests).

Usage:

    python scripts/check_contract.py [path ...]

Exit codes:
    0 - no violations
    1 - at least one violation found
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Critical paths where placeholders, TODOs and hardcoded success are forbidden.
CRITICAL_PATH_RE = re.compile(
    r"^(backend|scripts)/(agents|strategies|services|domain|data|evidence|api|adapters|security|storage)/"
)

# Test files are allowed to use mocks and placeholders.
TEST_PATH_RE = re.compile(r"(/tests/|test_|_test\.py$)")

HARDCODED_SUCCESS_RE = re.compile(
    r"(?:\bpassed\s*=\s*True|\b(?:c\d|P\d)\s*=\s*True)\s*(?:#.*)?$",
    re.MULTILINE,
)
TODO_PLACEHOLDER_RE = re.compile(r"(?i)\b(?:TODO|FIXME|XXX|placeholder|stub)\b")
MOCK_RE = re.compile(
    r"\b(?:mock|Mock|MagicMock|patch|PropertyMock|AsyncMock|mock_)\b"
)

# Line numbers are 1-based.
VIOLATION_TYPES = (
    "hardcoded_success",
    "todo_placeholder",
    "mock_in_production",
    "tautological_adversarial_test",
)

ADVERSARIAL_RE = re.compile(r"backend/tests/adversarial/test_t\d+\.py$")
# Imports that do not count as "exercising a production component".
_NON_COMPONENT_IMPORTS = ("backend.tests", "backend.domain")


def _posix(path: Path) -> str:
    # Windows paths use backslashes; the regexes are written for "/".
    return Path(path).as_posix()


def _is_test_file(path: Path) -> bool:
    return bool(TEST_PATH_RE.search(_posix(path)))


def _is_critical_path(path: Path) -> bool:
    rel = Path(path)
    # Only backend/ and scripts/ are considered critical for this check.
    try:
        rel = rel.relative_to(Path.cwd())
    except ValueError:
        pass
    return bool(CRITICAL_PATH_RE.match(_posix(rel)))


def scan_file(path: Path) -> list[tuple[int, str, str, str]]:
    """Return list of (line_no, violation_type, message, line_text)."""
    findings: list[tuple[int, str, str, str]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return findings

    lines = text.splitlines()

    # Hardcoded success literals.
    for i, line in enumerate(lines, start=1):
        m = HARDCODED_SUCCESS_RE.search(line)
        if m:
            findings.append(
                (i, "hardcoded_success", f"hardcoded success literal: {m.group(0)!r}", line.strip())
            )

    # TODO / placeholder markers in critical paths only.
    if _is_critical_path(path):
        for i, line in enumerate(lines, start=1):
            m = TODO_PLACEHOLDER_RE.search(line)
            if m:
                findings.append(
                    (i, "todo_placeholder", f"placeholder/todo marker: {m.group(0)!r}", line.strip())
                )

    if ADVERSARIAL_RE.search(_posix(path)):
        findings.extend(scan_adversarial_test(path))

    # Mocks in production (non-test) code.
    if not _is_test_file(path) and _is_critical_path(path):
        for i, line in enumerate(lines, start=1):
            # Ignore comments that merely mention "mock" in docstrings? Keep it
            # strict: any mock usage in production critical code is flagged.
            m = MOCK_RE.search(line)
            if m:
                findings.append(
                    (i, "mock_in_production", f"mock usage in production code: {m.group(0)!r}", line.strip())
                )

    return findings


def scan_adversarial_test(path: Path) -> list[tuple[int, str, str, str]]:
    """An adversarial test must exercise a real component or be skipped (NOT_RUN).

    Flags: ``assert True``; a file whose non-skipped tests import no production
    module (only ``backend.domain`` models / test helpers do not count).
    """
    import ast

    findings: list[tuple[int, str, str, str]] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return findings
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Constant) and node.test.value is True:
            findings.append((node.lineno, "tautological_adversarial_test", "assert True", "assert True"))

    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    component_imports = {
        m
        for m in modules
        if m.startswith("backend.") and not m.startswith(_NON_COMPONENT_IMPORTS)
    }
    # Helpers under backend.tests that drive real components count via their own imports.
    if any(m.startswith("backend.tests.adversarial._replay_helpers") or m.startswith("backend.tests.test_") for m in modules):
        component_imports.add("via_helper")

    tests = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]

    def _skipped(fn: ast.FunctionDef) -> bool:
        return any("skip" in ast.unparse(d) for d in fn.decorator_list)

    active = [fn for fn in tests if not _skipped(fn)]
    if active and not component_imports:
        findings.append(
            (
                active[0].lineno,
                "tautological_adversarial_test",
                "adversarial test imports no production component (constants only?)",
                active[0].name,
            )
        )
    return findings


def scan_paths(paths: list[Path]) -> list[tuple[Path, int, str, str, str]]:
    all_findings: list[tuple[Path, int, str, str, str]] = []
    for path in paths:
        if path.is_dir():
            for py in sorted(path.rglob("*.py")):
                for line_no, vtype, msg, line_text in scan_file(py):
                    all_findings.append((py, line_no, vtype, msg, line_text))
        elif path.is_file() and path.suffix == ".py":
            for line_no, vtype, msg, line_text in scan_file(path):
                all_findings.append((path, line_no, vtype, msg, line_text))
    return all_findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Detect contract violations (hardcoded success, TODOs, mocks in production)."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=[Path("backend"), Path("scripts")],
        help="Files or directories to scan (default: backend scripts).",
    )
    args = parser.parse_args(argv)

    scan_paths_list = [Path(p) for p in args.paths]
    findings = scan_paths(scan_paths_list)

    if findings:
        print(f"check_contract: {len(findings)} violation(s) found", file=sys.stderr)
        for path, line_no, vtype, msg, line_text in findings:
            print(f"  ! {path}:{line_no} [{vtype}] {msg}", file=sys.stderr)
            print(f"      {line_text}", file=sys.stderr)
        return 1

    print("check_contract: OK (no contract violations found)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
