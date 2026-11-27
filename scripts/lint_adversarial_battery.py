"""Lint the adversarial battery.

Checks:

* Every ID in ``backend/tests/adversarial/battery.yaml`` has a corresponding
  test file; otherwise it is reported as ``NOT_RUN``.
* No test mocks the component under test (mocks are only allowed at external
  boundaries: broker, AI provider, remote DB).

Usage:

    python scripts/lint_adversarial_battery.py

Exit codes:
    0 - battery is clean
    1 - violations found
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

BATTERY_PATH = Path("backend/tests/adversarial/battery.yaml")
TEST_DIR = Path("backend/tests/adversarial")

# Patterns that indicate mocking of the component under test.
MOCK_PATTERNS = [
    re.compile(r"\bMock\b"),
    re.compile(r"\bMagicMock\b"),
    re.compile(r"\bPropertyMock\b"),
    re.compile(r"\bAsyncMock\b"),
    re.compile(r"\bpatch\b"),
    re.compile(r"\bmock_\w+"),
    re.compile(r"@patch\b"),
]


def load_battery() -> dict:
    with open(BATTERY_PATH, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _has_mock_usage(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    for pat in MOCK_PATTERNS:
        if pat.search(text):
            return True
    return False


def main() -> int:
    battery = load_battery()
    entries = battery.get("battery", {})
    violations: list[str] = []
    not_run: list[str] = []

    for test_id, entry in sorted(entries.items()):
        test_path = Path(entry.get("test", ""))
        if not test_path.exists():
            not_run.append(test_id)
            violations.append(
                f"{test_id}: NOT_RUN — test file missing: {entry.get('test', '(none)')}"
            )
            continue
        if _has_mock_usage(test_path):
            violations.append(
                f"{test_id}: REJECTED — test mocks the component under test: {test_path}"
            )

    if not_run:
        print("IDs without tests (NOT_RUN):")
        for tid in sorted(not_run):
            print(f"  - {tid}")

    if violations:
        print(f"\nlint_adversarial_battery: {len(violations)} violation(s)")
        for v in violations:
            print(f"  ! {v}")
        return 1

    print(
        f"lint_adversarial_battery: OK ({len(entries)} IDs, all have tests, no in-component mocks)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
