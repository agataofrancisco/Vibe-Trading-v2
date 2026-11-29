"""T016: Cost stress not executed — G3 cannot pass.

Exercises the REAL QuantEvaluator verdict with otherwise excellent holdout
numbers: without run_cost_stress(), P6 is NOT_RUN and the verdict is not PASS.
"""

from __future__ import annotations

from backend.agents.quant_evaluation import QuantEvaluator
from backend.domain.models import EngineConfig


def _evaluator() -> QuantEvaluator:
    return QuantEvaluator(
        config=EngineConfig(),
        data_loader=lambda symbol, tf: None,
        symbols=["XAUUSD"],
        timeframes=["M15"],
        cost_model=None,
        min_sample_size=10,
        # F (Jev + DeepSeek) is treated as having run: the subject here is the missing cost stress.
        ai_clients={"jev": object(), "deepseek": object()},
    )


_GREAT = {
    "expectancy_r": 0.5,
    "profit_factor": 3.0,
    "max_drawdown_r": 2.0,
    "max_drawdown_pct": 2.0,
    "trades": 500,
    "net_r_total": 250.0,
}


def test_t016_verdict_without_cost_stress_is_not_validated():
    verdict = _evaluator()._profitability_verdict({}, {"F": dict(_GREAT), "A": {"net_r_total": 0.0}})

    p6 = next(c for c in verdict["criteria"] if c["id"] == "P6")
    assert p6["state"] == "NOT_RUN"
    assert p6["passed"] is False
    assert verdict["verdict_state"] == "NOT_RUN"
    assert verdict["quantitatively_validated"] is False


def test_t016_executed_failing_stress_is_fail_not_pass():
    evaluator = _evaluator()
    evaluator._cost_stress_result = {
        "executed": True,
        "passed": False,
        "state": "FAIL",
        "value": False,
        "detail": {},
    }
    verdict = evaluator._profitability_verdict({}, {"F": dict(_GREAT), "A": {"net_r_total": 0.0}})
    assert verdict["verdict_state"] == "FAIL"
    assert verdict["quantitatively_validated"] is False
