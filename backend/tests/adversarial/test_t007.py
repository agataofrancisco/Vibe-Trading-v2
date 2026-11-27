"""T007: Jev returns invalid JSON — audited fallback to the deterministic verdict.

Exercises the REAL JevClient and evaluate_proposal; only the HTTP transport
(external boundary) is faked.
"""

from __future__ import annotations

from backend.agents.jev import JevContext, deterministic_verdict, evaluate_proposal
from backend.agents.jev_llm import JevClient
from backend.tests.test_agent_jev_llm import FakeHTTP, _proposal, _settings


class _NotJsonResponse:
    status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self):
        raise ValueError("Expecting value: line 1 column 1 (char 0)")


def test_t007_invalid_json_falls_back_to_deterministic_with_audit():
    http = FakeHTTP([_NotJsonResponse(), _NotJsonResponse()])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)
    proposal = _proposal()
    context = JevContext()

    verdict = evaluate_proposal(proposal, context, mode="hybrid", llm_client=client)
    deterministic = deterministic_verdict(proposal, context)

    assert verdict.source == "fallback"
    assert any(r.startswith("llm_fallback:") for r in verdict.reasons)
    assert verdict.probability == deterministic.probability
    assert verdict.size_multiplier <= deterministic.size_multiplier
    assert client.last_error is not None  # cause is recorded
    assert len(http.calls) == 2  # bounded: one retry, then give up
