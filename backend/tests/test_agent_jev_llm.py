from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
import pytest

from backend.agents.base import build_proposal
from backend.agents.jev import (
    JevContext,
    deterministic_verdict,
    evaluate_proposal,
)
from backend.agents.jev_llm import JevClient, JevLLMClient, JevSettings
from backend.domain.agent_models import AgentFeatures


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request(
                "POST",
                "https://openrouter.ai/api/alpha/decisions",
            )
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=request,
                response=response,
            )

    def json(self):
        return self._payload


class FakeHTTP:
    def __init__(self, responses=None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict] = []
        self.closed = False

    def post(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if not self.responses:
            raise AssertionError("No fake response left.")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


def _proposal(*, quality: float = 70.0, minute: int = 0):
    return build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M5",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        confidence=0.7,
        quality_score=quality,
        features=AgentFeatures(),
        bar_timestamp=datetime(2026, 1, 5, 8, minute),
    )


def _settings(**overrides) -> JevSettings:
    payload = {
        "api_key": "test-key",
        "min_quality": 0.0,
        "cache_ttl_sec": 60.0,
        "max_calls_per_min": 20,
        "failure_threshold": 3,
        "circuit_open_sec": 900.0,
    }
    payload.update(overrides)
    return JevSettings(**payload)


def _response(
    *,
    choice: str = "approve",
    approve: float = 0.7,
    reduce: float = 0.2,
    reject: float = 0.1,
    score: float = 3.0,
    confidence: float = 0.82,
    nouls: dict[str, float] | None = None,
) -> dict[str, Any]:
    values = {
        "direction_supported": 0.9,
        "regime_fit": 0.8,
        "execution_fit": 0.8,
        "risk_reward_ok": 0.8,
        "state_sufficient": 0.9,
    }
    values.update(nouls or {})
    return {
        "model": "typesafe/jev-1.14-20261014",
        "answers": {
            "recommendation": {
                "type": "choice",
                "choice": choice,
                "confidence": confidence,
                "probabilities": {
                    "approve": approve,
                    "reduce": reduce,
                    "reject": reject,
                },
            },
            "setup_quality": {
                "type": "score",
                "score": score,
                "confidence": 0.77,
                "probabilities": {
                    "0": 0.05,
                    "1": 0.1,
                    "2": 0.2,
                    "3": 0.4,
                    "4": 0.25,
                },
            },
            **{
                name: {"type": "noul", "noul": value}
                for name, value in values.items()
            },
        },
        "usage": {
            "input_tokens": 512,
            "output_tokens": 0,
            "cost": 0.000021504,
        },
    }


def test_jev_success_returns_typed_verdict() -> None:
    http = FakeHTTP([FakeResponse(_response())])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)
    proposal = _proposal()

    verdict = client.evaluate(proposal, JevContext(regime="trending"))

    assert verdict is not None
    assert verdict.source == "llm"
    assert verdict.proposal_id == proposal.proposal_id
    assert verdict.probability == pytest.approx(0.9)
    assert verdict.confidence == pytest.approx(0.82)
    assert verdict.recommendation == "approve"
    assert verdict.size_multiplier == pytest.approx(1.0)
    assert verdict.regime == "trending"
    assert verdict.model == "typesafe/jev-1.14-20261014"
    assert verdict.signals["approve_probability"] == pytest.approx(0.7)
    assert verdict.signals["accept_probability"] == pytest.approx(0.9)
    assert verdict.signals["quality_score"] == pytest.approx(3.0)
    assert verdict.signals["usage"]["cost"] == pytest.approx(0.000021504)
    assert any(reason == "jev_quality_probability=0.750" for reason in verdict.reasons)
    assert any(reason.startswith("jev_cost_usd=") for reason in verdict.reasons)

    assert len(http.calls) == 1
    call = http.calls[0]
    assert call["url"] == "https://openrouter.ai/api/alpha/decisions"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["model"] == "typesafe/jev-1.14"
    assert "messages" not in call["json"]
    assert "temperature" not in call["json"]
    assert "max_tokens" not in call["json"]

    state = call["json"]["state"]
    assert state["proposal"]["symbol"] == "XAUUSD"
    assert "entry" not in state["proposal"]
    assert "stop_loss" not in state["proposal"]
    assert "take_profit" not in state["proposal"]

    questions = call["json"]["questions"]
    assert questions["recommendation"]["type"] == "choice"
    assert questions["setup_quality"]["type"] == "score"
    assert questions["regime_fit"]["type"] == "noul"
    assert questions["state_sufficient"]["type"] == "noul"


def test_jev_reduce_choice_uses_half_size() -> None:
    http = FakeHTTP(
        [
            FakeResponse(
                _response(choice="reduce", approve=0.2, reduce=0.7, reject=0.1)
            )
        ]
    )
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert verdict.probability == pytest.approx(0.9)
    assert verdict.recommendation == "reduce"
    assert verdict.size_multiplier == pytest.approx(0.5)


def test_jev_reject_choice_uses_zero_size() -> None:
    http = FakeHTTP(
        [
            FakeResponse(
                _response(choice="reject", approve=0.1, reduce=0.2, reject=0.7)
            )
        ]
    )
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert verdict.probability == pytest.approx(0.3)
    assert verdict.recommendation == "reject"
    assert verdict.size_multiplier == pytest.approx(0.0)


def test_jev_code_rejects_when_state_is_insufficient() -> None:
    http = FakeHTTP(
        [FakeResponse(_response(nouls={"state_sufficient": 0.1}))]
    )
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert verdict.recommendation == "reject"
    assert verdict.size_multiplier == pytest.approx(0.0)
    assert "jev_state_insufficient" in verdict.reasons


def test_jev_code_reduces_when_execution_is_weak() -> None:
    http = FakeHTTP(
        [FakeResponse(_response(nouls={"execution_fit": 0.1}))]
    )
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert verdict.recommendation == "reduce"
    assert verdict.size_multiplier == pytest.approx(0.5)
    assert "jev_weak:execution_fit" in verdict.reasons


def test_jev_code_reduces_low_confidence_approve() -> None:
    http = FakeHTTP([FakeResponse(_response(confidence=0.30))])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert verdict.confidence == pytest.approx(0.30)
    assert verdict.recommendation == "reduce"
    assert verdict.size_multiplier == pytest.approx(0.5)
    assert "jev_low_confidence" in verdict.reasons


def test_jev_timeout_falls_back_without_retry() -> None:
    http = FakeHTTP([httpx.TimeoutException("timed out")])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error is not None
    assert client.last_error.startswith("timeout:")
    assert len(http.calls) == 1


def test_jev_invalid_response_is_retried_once() -> None:
    http = FakeHTTP([FakeResponse({}), FakeResponse(_response())])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert verdict.probability == pytest.approx(0.9)
    assert len(http.calls) == 2
    assert http.calls[1]["json"]["model"] == "typesafe/jev-1.14"
    assert "messages" not in http.calls[1]["json"]


def test_jev_invalid_response_twice_returns_none() -> None:
    http = FakeHTTP([FakeResponse({}), FakeResponse({})])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error is not None
    assert len(http.calls) == 2


def test_jev_non_retryable_http_error_returns_none() -> None:
    http = FakeHTTP([FakeResponse({}, status_code=400)])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error is not None
    assert client.last_error.startswith("http_400:")
    assert len(http.calls) == 1


def test_jev_cache_reuses_verdict_without_http() -> None:
    http = FakeHTTP([FakeResponse(_response())])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)
    proposal = _proposal()

    first = client.evaluate(proposal, JevContext())
    second = client.evaluate(proposal, JevContext())

    assert first is not None
    assert second is first
    assert len(http.calls) == 1


def test_jev_missing_api_key_skips_without_http() -> None:
    http = FakeHTTP()
    client = JevClient(
        _settings(api_key=None),
        http_client=http,
        clock=lambda: 100.0,
    )

    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error == "missing_api_key"
    assert http.calls == []


def test_jev_min_quality_skips_without_http() -> None:
    http = FakeHTTP()
    client = JevClient(
        _settings(min_quality=80.0),
        http_client=http,
        clock=lambda: 100.0,
    )

    assert client.evaluate(_proposal(quality=70.0), JevContext()) is None
    assert client.last_error == "below_min_quality"
    assert http.calls == []


def test_jev_rate_limit_blocks_second_call() -> None:
    http = FakeHTTP([FakeResponse(_response())])
    client = JevClient(
        _settings(max_calls_per_min=1, cache_ttl_sec=0.0),
        http_client=http,
        clock=lambda: 100.0,
    )

    first = client.evaluate(_proposal(minute=0), JevContext())
    second = client.evaluate(_proposal(minute=1), JevContext())

    assert first is not None
    assert second is None
    assert client.last_error is not None
    assert "cap reached" in client.last_error
    assert len(http.calls) == 1


def test_jev_circuit_breaker_opens_and_recovers() -> None:
    now = [0.0]
    http = FakeHTTP(
        [
            httpx.TimeoutException("one"),
            httpx.TimeoutException("two"),
            httpx.TimeoutException("three"),
        ]
    )
    client = JevClient(
        _settings(cache_ttl_sec=0.0),
        http_client=http,
        clock=lambda: now[0],
    )

    for _ in range(3):
        assert client.evaluate(_proposal(), JevContext()) is None
    assert len(http.calls) == 3
    assert client._circuit_open() is True

    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error == "circuit_open"
    assert len(http.calls) == 3

    now[0] = 901.0
    http.responses.append(FakeResponse(_response()))
    recovered = client.evaluate(_proposal(), JevContext())
    assert recovered is not None
    assert len(http.calls) == 4
    assert client._circuit_open() is False


def test_open_circuit_uses_deterministic_fallback() -> None:
    now = [0.0]
    http = FakeHTTP(
        [
            httpx.TimeoutException("one"),
            httpx.TimeoutException("two"),
            httpx.TimeoutException("three"),
        ]
    )
    client = JevClient(
        _settings(cache_ttl_sec=0.0),
        http_client=http,
        clock=lambda: now[0],
    )
    proposal = _proposal()
    context = JevContext()

    for _ in range(3):
        assert client.evaluate(proposal, context) is None
    assert client._circuit_open() is True

    expected = deterministic_verdict(proposal, context)
    fallback = evaluate_proposal(
        proposal,
        context,
        mode="hybrid",
        llm_client=client,
    )
    assert fallback.source == "fallback"
    assert fallback.probability == expected.probability
    assert fallback.recommendation == expected.recommendation
    assert "llm_fallback:llm_unavailable" in fallback.reasons


def test_jev_never_mutates_proposal_prices() -> None:
    http = FakeHTTP([FakeResponse(_response())])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)
    proposal = _proposal()
    before = proposal.model_dump()

    verdict = evaluate_proposal(
        proposal,
        JevContext(),
        mode="hybrid",
        llm_client=client,
    )

    assert verdict.source == "hybrid"
    assert proposal.model_dump() == before
    assert "entry" not in verdict.model_dump()
    assert "stop_loss" not in verdict.model_dump()
    assert "take_profit" not in verdict.model_dump()


def test_jev_ignores_price_like_fields_in_answers() -> None:
    payload = _response()
    payload["answers"]["entry"] = 9999.0
    payload["answers"]["stop_loss"] = 1.0
    payload["answers"]["take_profit"] = 2.0
    http = FakeHTTP([FakeResponse(payload)])
    client = JevClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    dumped = verdict.model_dump()
    assert "entry" not in dumped
    assert "stop_loss" not in dumped
    assert "take_profit" not in dumped


def test_jev_settings_from_env_normalizes_openrouter_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1/")
    monkeypatch.setenv("OPENROUTER_MODEL", "~typesafe/jev-latest")
    monkeypatch.setenv("OPENROUTER_DECISIONS_PATH", "alpha/decisions")

    settings = JevSettings.from_env()

    assert settings.api_key == "env-key"
    assert settings.base_url == "https://openrouter.ai/api"
    assert settings.model == "~typesafe/jev-latest"
    assert settings.decisions_path == "/alpha/decisions"


def test_jev_llm_client_alias_still_works() -> None:
    http = FakeHTTP([FakeResponse(_response())])
    client = JevLLMClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is not None
