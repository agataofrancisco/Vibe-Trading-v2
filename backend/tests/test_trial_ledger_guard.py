"""Strategy metrics only come out of the trial ledger (trial-ledger, "Single evaluation entry point").

Running the replay kernel directly produces metrics that no Deflated Sharpe
ever sees. Outside the kernel's own package, a module may only do so if it
routes the run through ``evaluate_candidate`` / ``run_recorded`` (or a
``QuantEvaluator`` created with a ledger). Legacy diagnostic scripts are listed
in ``LEGACY_DIRECT_RUNNERS``: their output is not evidence, and the list may
only shrink.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KERNEL_CALLS = {
    "GlobalReplayEngine",
    "ReplayPipelineDriver",
    "replay_agent_walk_forward",
    "replay_history",
    "run_agent_replay",
    "run_group_replay",
}
LEDGER_CALLS = {"evaluate_candidate", "run_recorded"}
# The kernel itself and the research package that wraps it.
KERNEL_OWNERS = ("backend/agents/", "backend/research/")
# Diagnostic scripts that predate the ledger. Not G3 evidence. Shrink only.
LEGACY_DIRECT_RUNNERS = {
    "scripts/backtest_multi_agent_ctrader.py",
    "scripts/replay_multi_agent_walk_forward.py",
}


def _called_names(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            names.add(func.id if isinstance(func, ast.Name) else getattr(func, "attr", ""))
    return names


def _quant_evaluator_without_ledger(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "QuantEvaluator":
            if not any(k.arg == "ledger" for k in node.keywords):
                return True
    return False


def _python_files():
    for base in (ROOT / "backend", ROOT / "scripts"):
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith("backend/tests/") or rel.startswith(KERNEL_OWNERS):
                continue
            yield rel, ast.parse(path.read_text(encoding="utf-8"))


def _direct_runners() -> dict[str, list[str]]:
    found = {}
    for rel, tree in _python_files():
        called = _called_names(tree)
        direct = sorted(called & KERNEL_CALLS)
        if (direct and not called & LEDGER_CALLS) or _quant_evaluator_without_ledger(tree):
            found[rel] = direct or ["QuantEvaluator(without ledger)"]
    return found


def test_no_metrics_bypass_the_ledger():
    bypass = {f: c for f, c in _direct_runners().items() if f not in LEGACY_DIRECT_RUNNERS}
    assert not bypass, (
        "These modules run the replay kernel without recording the trial. Route the run through "
        f"backend.research.trial_ledger.evaluate_candidate (or pass ledger= to QuantEvaluator): {bypass}"
    )


def test_legacy_list_only_shrinks():
    stale = sorted(LEGACY_DIRECT_RUNNERS - set(_direct_runners()))
    assert not stale, f"These scripts no longer bypass the ledger; remove them from LEGACY_DIRECT_RUNNERS: {stale}"


def test_evidence_runner_goes_through_the_ledger():
    tree = ast.parse((ROOT / "backend" / "run_backtest_real.py").read_text(encoding="utf-8"))
    assert "evaluate_candidate" in _called_names(tree)
