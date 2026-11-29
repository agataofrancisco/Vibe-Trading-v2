"""QuantEvaluator records every replay in the trial ledger and gates on DSR/PBO (trial-ledger)."""

from __future__ import annotations

import pytest

from backend.agents.quant_evaluation import ABLATION_GROUPS, AblationPipelineFactory, QuantEvaluator
from backend.research.trial_ledger import HoldoutViolationError, TrialLedger
from backend.tests.test_quant_evaluation import _FakeCostModel, _instrument_reality, _make_config, _make_df

DATA = {"XAUUSD": {"M15": _make_df(n=300)}}


def _evaluator(ledger=None, family=None, primary="B") -> QuantEvaluator:
    return QuantEvaluator(
        config=_make_config(),
        data_loader=lambda symbol, tf: DATA[symbol][tf],
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=_FakeCostModel(),
        starting_equity=10_000.0,
        pipeline_factory=AblationPipelineFactory(instrument_realities={"XAUUSD": _instrument_reality()}),
        ledger=ledger,
        family_id=family,
        primary_group=primary,
    )


def _criteria(result: dict) -> dict[str, dict]:
    return {c["id"]: c for c in result["verdict"]["criteria"]}


def test_without_ledger_selection_criteria_are_not_run_and_block_validation():
    result = _evaluator().evaluate(DATA)
    criteria = _criteria(result)
    assert criteria["P7"]["state"] == "NOT_RUN"
    assert criteria["P8"]["state"] == "NOT_RUN"
    assert result["verdict"]["quantitatively_validated"] is False


def test_every_fold_and_holdout_replay_is_recorded(tmp_path):
    ledger = TrialLedger(tmp_path)
    ev = _evaluator(ledger, "exploratory:ablation")
    n_folds = len(ev._splits(300))
    result = ev.evaluate(DATA)

    trials = ledger.trials("exploratory:ablation")
    design = [t for t in trials if t.window["role"] == "design"]
    holdout = [t for t in trials if t.window["role"] == "holdout"]
    # Only arms A and B run offline; C-H need external model clients and are BLOCKED, not recorded.
    runnable = [g for g in ABLATION_GROUPS if g.group_id in {"A", "B"}]
    assert len(design) == n_folds * len(runnable)
    assert len(holdout) == len(runnable)
    assert all(t.origin == "evaluator" and t.status == "ok" for t in trials)

    criteria = _criteria(result)
    assert criteria["P7"]["n_trials"] == len(design)  # N from the ledger
    assert criteria["P7"]["state"] in {"PASS", "FAIL", "INSUFFICIENT_EVIDENCE"}
    assert result["verdict"]["family_report"]["family_id"] == "exploratory:ablation"
    assert ledger.family_state("exploratory:ablation")["frozen"] is True


def test_primary_arm_needing_external_models_is_blocked_not_faked():
    result = _evaluator(primary="F").evaluate(DATA)
    criteria = _criteria(result)
    assert result["groups"]["F"]["holdout_result"]["state"] == "NOT_RUN"
    assert {criteria[k]["state"] for k in ("P1", "P2")} == {"BLOCKED"}
    assert {criteria[k]["state"] for k in ("P7", "P8")} == {"NOT_RUN"}
    assert result["verdict"]["verdict_state"] == "BLOCKED"
    assert result["verdict"]["quantitatively_validated"] is False


def test_arms_run_the_real_agent_pipeline():
    result = _evaluator().evaluate(DATA)
    holdout_a = result["groups"]["A"]["holdout_result"]
    assert "decisions" in holdout_a  # driver metrics: the agents were consulted
    assert holdout_a.get("state") != "BLOCKED"


def test_holdout_cannot_be_reused_by_a_second_evaluation(tmp_path):
    ledger = TrialLedger(tmp_path)
    _evaluator(ledger, "exploratory:ablation").evaluate(DATA)
    with pytest.raises(HoldoutViolationError, match="single-use"):
        _evaluator(ledger, "exploratory:ablation").evaluate(DATA)


def test_ledger_and_family_go_together(tmp_path):
    with pytest.raises(ValueError):
        _evaluator(TrialLedger(tmp_path), None)


def test_holdout_can_stay_reserved(tmp_path):
    ledger = TrialLedger(tmp_path)
    ev = QuantEvaluator(
        config=_make_config(), data_loader=lambda symbol, tf: DATA[symbol][tf], symbols=["XAUUSD"],
        timeframes=["M15"], cost_model=_FakeCostModel(), ledger=ledger, family_id="exploratory:reserved",
        primary_group="B", include_holdout=False,
        pipeline_factory=AblationPipelineFactory(instrument_realities={"XAUUSD": _instrument_reality()}),
    )
    result = ev.evaluate(DATA)
    trials = ledger.trials("exploratory:reserved")
    assert trials and all(t.window["role"] != "holdout" for t in trials)
    assert ledger.family_state("exploratory:reserved")["frozen"] is False
    criteria = _criteria(result)
    assert {criteria[k]["state"] for k in ("P1", "P2", "P3", "P4")} == {"NOT_RUN"}
    assert result["verdict"]["quantitatively_validated"] is False


def test_windows_align_timeframes_by_time_and_split_on_the_finest():
    m15 = _make_df(n=400, tf_minutes=15)
    h1 = _make_df(n=400, start="2026-01-01 00:00:00", tf_minutes=60)
    d1 = _make_df(n=60, start="2025-11-01 00:00:00", tf_minutes=1440)
    data = {"XAUUSD": {"M15": m15, "H1": h1, "D1": d1}}
    ev = QuantEvaluator(
        config=_make_config(), data_loader=lambda s, tf: data[s][tf], symbols=["XAUUSD"],
        timeframes=["D1", "H1", "M15"], cost_model=_FakeCostModel(),
    )
    assert ev._primary_tf() == "M15"  # not alphabetical "D1"
    window = ev._window_data(data, 100, 200)["XAUUSD"]
    assert window["M15"].index[0] == m15.index[100] and window["M15"].index[-1] == m15.index[199]
    end = m15.index[199]
    assert window["H1"].index[-1] <= end  # same period as the primary window
    assert window["H1"].index[0] == h1.index[0]  # history kept as context
    assert len(window["H1"]) != 100  # not the same integer positions as M15
