"""T009: Model suggests more risk — final risk never exceeds the policy base.

Exercises the REAL analyst validator (rejects the extra field) and the REAL
composition truth table (multiplier = min of factors, never > 1).
"""

from __future__ import annotations

import itertools

from backend.agents.analyst_schema import validate_analyst_response
from backend.agents.composition import compose


def test_t009_size_multiplier_field_from_model_is_rejected():
    payload = {
        "schema_version": "2",
        "snapshot_id": "S1",
        "proposal_id": "P1",
        "recommendation": "RETAIN",
        "regime": "TREND_UP",
        "conflict": "NONE",
        "uncertainty": "LOW",
        "summary": "Strong setup, increase size",
        "size_multiplier": 1.5,
    }
    ok, code = validate_analyst_response(payload, "S1", "P1", set())
    assert ok is False
    assert code == "INVALID_SCHEMA"


def test_t009_composition_never_exceeds_local_or_risk_gate():
    locals_ = ["approve", "reduce", "reject"]
    jevs = ["retain", "reduce", "abstain", "timeout", "invalid"]
    analysts = ["retain", "reduce", "abstain", "reject_advisory", None]
    gates = [1.0, 0.5, 0.0]
    local_cap = {"approve": 1.0, "reduce": 0.5, "reject": 0.0}
    for local, jev, analyst, gate in itertools.product(locals_, jevs, analysts, gates):
        result = compose(local=local, jev=jev, analyst=analyst, risk_gate_multiplier=gate)
        assert result.multiplier <= 1.0
        assert result.multiplier <= gate
        assert result.multiplier <= local_cap[local], (local, jev, analyst, gate, result)
