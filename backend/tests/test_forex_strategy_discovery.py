from datetime import datetime, timezone

import pytest

from backend.research.forex_strategy_discovery import (
    CostManifest,
    FxPairCandidate,
    HoldoutGate,
    StrategyRule,
    assess_executability,
    conclude,
    form_shortlist,
    freeze_plan,
    run_comparison_matrix,
    select_validation_candidate,
    snapshot_bars,
)


def _pair(symbol: str, *, testable: bool = True) -> FxPairCandidate:
    return FxPairCandidate(
        symbol=symbol,
        broker_available=True,
        history_bars={"H1": 10_000} if testable else {},
        verified_costs=testable,
        minimum_lots=0.01 if testable else None,
        lot_step=0.01 if testable else None,
        quote_currency="USD",
        conversion_ready=testable,
        not_testable_reason=None if testable else "missing broker history",
    )


def _rule(rule_id: str = "session-v1") -> StrategyRule:
    return StrategyRule(
        rule_id=rule_id,
        family="session",
        indicators=(),
        signal_formula="enter at session close when the session return is positive",
        entry="next executable open",
        stop="1 ATR",
        exit="session close or stop",
        invalidation="cancel after the next session",
        horizons=("H1",),
        hypothesis="session effects may persist after costs",
    )


def test_shortlist_is_data_based_and_does_not_replace_not_testable_pairs():
    shortlist = form_shortlist([_pair("EURUSD"), _pair("USDJPY", testable=False), _pair("GBPUSD")])
    assert [pair.symbol for pair in shortlist.selected] == ["EURUSD", "GBPUSD"]
    assert shortlist.excluded[0].symbol == "USDJPY"
    assert shortlist.excluded[0].not_testable_reason == "missing broker history"


def test_plan_caps_rules_and_cells_before_evaluation():
    shortlist = form_shortlist([_pair("EURUSD"), _pair("USDJPY"), _pair("GBPUSD"), _pair("AUDUSD")])
    plan = freeze_plan(shortlist, [_rule("a"), _rule("b"), _rule("c")])
    assert len(plan.cells) == 12
    assert plan.research_only is True
    with pytest.raises(ValueError):
        freeze_plan(shortlist, [_rule("a"), _rule("b"), _rule("c"), _rule("d")])


def test_matrix_records_failures_and_cost_stress():
    plan = freeze_plan(form_shortlist([_pair("EURUSD")]), [_rule()])

    def evaluate(symbol, rule, horizon):
        raise RuntimeError("data gap")

    cells = run_comparison_matrix(plan, evaluate)
    assert len(cells) == 1
    assert cells[0].status == "error"
    assert "data gap" in cells[0].error


def test_validation_candidate_requires_net_edge_and_sample():
    plan = freeze_plan(form_shortlist([_pair("EURUSD")]), [_rule()])
    cells = run_comparison_matrix(
        plan,
        lambda *_: {"gross_pnl": 10, "net_pnl": -1, "net_r": -0.1, "trades": 50, "random_baseline": 0},
        cost_manifests={"EURUSD": CostManifest(0.1, 0.1, 0.1, 0.0)},
    )
    assert select_validation_candidate(cells) is None
    assert conclude(cells, None) == "NO_WINNER"


def test_ten_dollar_minimum_lot_is_separate_from_signal():
    result = assess_executability(minimum_lots=0.01, lot_step=0.01, estimated_margin=11, stop_risk=0.5)
    assert result.status == "NOT_EXECUTABLE"
    assert "margin" in result.reason


def test_snapshot_is_read_only_and_hashed():
    snapshot = snapshot_bars(
        "EURUSD", "H1",
        [{"timestamp": "2025-01-01T00:00:00+00:00", "close": 1.1}],
        source="fixture",
        bid_ask_available=False,
    )
    assert snapshot.read_only is True
    assert snapshot.content_hash
    assert snapshot.approximation
    assert snapshot.start == datetime(2025, 1, 1, tzinfo=timezone.utc)


def test_holdout_can_only_be_opened_once_per_frozen_plan():
    plan = freeze_plan(form_shortlist([_pair("EURUSD")]), [_rule()])
    gate = HoldoutGate()
    candidate = plan.cells[0]
    gate.open(plan, candidate)
    assert gate.opened_for(plan) == candidate
    with pytest.raises(RuntimeError, match="already been opened"):
        gate.open(plan, candidate)
