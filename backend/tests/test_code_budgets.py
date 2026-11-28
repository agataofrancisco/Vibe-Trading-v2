"""File-size and duplication budgets (architecture-fitness-gates). See scripts/code_budgets.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("code_budgets", ROOT / "scripts" / "code_budgets.py")
cb = importlib.util.module_from_spec(_spec)
sys.modules["code_budgets"] = cb
_spec.loader.exec_module(cb)


def test_repository_is_within_budget():
    sizes, duplicates = cb.scan()
    problems = cb.check(sizes, duplicates, cb.load_baseline())
    assert not problems, "Code budget exceeded:\n  " + "\n  ".join(problems)


def test_growth_of_a_large_file_is_rejected():
    baseline = {"file_lines": {"backend/x.py": 900}, "duplicate_blocks": []}
    assert cb.check({"backend/x.py": 900}, {}, baseline) == []
    assert "grew to 901" in cb.check({"backend/x.py": 901}, {}, baseline)[0]


def test_new_large_file_is_rejected():
    problems = cb.check({"backend/new.py": 501}, {}, {"file_lines": {}, "duplicate_blocks": []})
    assert problems and "new files max 500" in problems[0]


def test_new_duplicate_is_rejected_known_one_is_tolerated():
    baseline = {"file_lines": {}, "duplicate_blocks": ["aaa"]}
    assert cb.check({}, {"aaa": ["a.py:1", "b.py:9"]}, baseline) == []
    problems = cb.check({}, {"bbb": ["a.py:40", "c.py:2"]}, baseline)
    assert problems and "a.py:40" in problems[0]


def test_tightening_never_loosens():
    baseline = {"file_lines": {"a.py": 900, "b.py": 700}, "duplicate_blocks": ["d1", "d2"]}
    sizes = {"a.py": 850, "b.py": 720, "c.py": 600}  # b grew, c is new: neither may enter
    new = cb.tightened(sizes, {"d1": ["x"], "d3": ["y"]}, baseline)
    assert new["file_lines"] == {"a.py": 850, "b.py": 700}
    assert new["duplicate_blocks"] == ["d1"]


def test_detector_ignores_imports_comments_docstrings_and_brackets():
    text = '"""doc"""\nimport os\n# comment\n\n)\nx = 1\n'
    assert cb._significant_lines(text) == [(6, "x = 1")]
