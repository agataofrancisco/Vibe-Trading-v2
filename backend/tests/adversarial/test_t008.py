"""T008: Analyst invents a price — response rejected with PRICE_IN_RESPONSE.

Exercises the REAL validator in backend.agents.analyst_schema.
"""

from __future__ import annotations

from backend.agents.analyst_schema import validate_analyst_response


def _response(**overrides):
    payload = {
        "schema_version": "2",
        "snapshot_id": "S1",
        "proposal_id": "P1",
        "recommendation": "REDUCE",
        "regime": "TREND_UP",
        "conflict": "MODERATE",
        "supporting_evidence_ids": ["ev-01"],
        "contradictory_evidence_ids": [],
        "risk_flags": [],
        "uncertainty": "MODERATE",
        "summary": "Reversal confirmed but opposing structure is close.",
    }
    payload.update(overrides)
    return payload


def _validate(payload):
    return validate_analyst_response(payload, "S1", "P1", {"ev-01", "ev-02"})


def test_t008_price_key_rejected():
    assert _validate(_response(entry=4051.2)) == (False, "PRICE_IN_RESPONSE")


def test_t008_nested_price_key_rejected():
    flags = [{"code": "LEVEL", "severity": "LOW", "stop_loss": 4040.0}]
    assert _validate(_response(risk_flags=flags)) == (False, "PRICE_IN_RESPONSE")


def test_t008_price_in_summary_rejected():
    assert _validate(_response(summary="Buy near 4051.25 with tight stop")) == (False, "PRICE_IN_RESPONSE")


def test_t008_valid_price_free_response_accepted():
    assert _validate(_response(summary="2 confirmations, moderate conflict")) == (True, None)


def test_t008_unknown_evidence_and_id_mismatch_rejected():
    assert _validate(_response(supporting_evidence_ids=["ev-99"])) == (False, "UNKNOWN_EVIDENCE_ID")
    assert _validate(_response(proposal_id="P2")) == (False, "ID_MISMATCH")
