"""T015: Validated strategy code changes — new version, no inherited approval.

Exercises the REAL strategy registry source-hash check and the REAL
StrategyParameterSet versioning.
"""

from __future__ import annotations

from backend.strategies.contract import StrategyParameterSet
from backend.strategies.registry import get_strategy, get_strategy_definition


def test_t015_source_code_change_breaks_definition_match(monkeypatch):
    registered = get_strategy("sma_cross")
    definition = get_strategy_definition("sma_cross")
    assert registered.matches_definition(definition) is True

    original = registered._strategy_source()
    monkeypatch.setattr(registered, "_strategy_source", lambda: original + "\n# material change\n")

    assert registered.matches_definition(definition) is False


def test_t015_parameter_change_creates_new_version_without_freeze():
    base = StrategyParameterSet(
        strategy_id="ict_po3",
        version="1.0.0",
        params={"displacement_min_atr": 1.2},
        rationale="initial_hypothesis",
    )
    new = base.with_version("1.1.0", displacement_min_atr=1.3)
    assert (new.version, new.params["displacement_min_atr"]) == ("1.1.0", 1.3)
    assert base.params["displacement_min_atr"] == 1.2  # original untouched
    assert new.frozen_before_holdout is False  # no inherited freeze/approval
