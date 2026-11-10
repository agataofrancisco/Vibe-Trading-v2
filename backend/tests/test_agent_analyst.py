from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import httpx
import pytest

from backend.agents.base import build_proposal
from backend.agents.jev import JevContext, compose_hybrid, compose_with_analyst, evaluate_proposal
from backend.agents.jev_llm import JevClient, JevSettings
from backend.agents.llm_analyst import (
    AnalystClient,
    AnalystSettings,
    DeepSeekAnalystClient,
)
from backend.domain.agent_models import (
    AgentFeatures,
    AnalystRiskFlag,
    AnalystVerdict,
    JevVerdict,
)


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request(
                "POST",
                "https://openrouter.ai/api/v1/chat/completions",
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
        features=AgentFeatures(atr=1.2, ema_trend=1.0),
        bar_timestamp=datetime(2026, 1, 5, 8, minute),
    )


def _analyst_json(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "summary": "Trend continuation with aligned liquidity conditions.",
        "regime": "trending",
        "conflict": None,
        "risk_flags": [],
        "confidence": 0.7,
        "recommendation": "approve",
        "reasons": ["Clear structure", "Aligned regime"],
        "missing_information": ["Recent economic calendar"],
    }
    payload.update(overrides)
    return payload


def _chat_response(**overrides: Any) -> dict[str, Any]:
    content = json.dumps(_analyst_json(**overrides.pop("analyst", {})))
    payload = {
        "id": "chatcmpl-analyst",
        "model": "deepseek/deepseek-v4.1-flash-1017",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
        "usage": {
            "prompt_tokens": 512,
            "completion_tokens": 120,
            "total_tokens": 632,
        },
    }
    payload.update(overrides)
    if "content" in overrides:
        payload["choices"][0]["message"]["content"] = overrides["content"]
    return payload


def _settings(**overrides) -> AnalystSettings:
    payload = {
        "enabled": True,
        "api_key": "test-key",
        "min_quality": 0.0,
        "cache_ttl_sec": 60.0,
        "max_calls_per_min": 20,
        "failure_threshold": 3,
        "circuit_open_sec": 900.0,
    }
    payload.update(overrides)
    return AnalystSettings(**payload)


def _jev_verdict(proposal) -> JevVerdict:
    return JevVerdict(
        proposal_id=proposal.proposal_id,
        source="llm",
        probability=0.8,
        confidence=0.6,
        recommendation="approve",
        size_multiplier=1.0,
        model="typesafe/jev-1.14",
    )


def _strong_proposal() -> Any:
    return build_proposal(
        agent="scalper",
        symbol="XAUUSD",
        timeframe="M5",
        direction="long",
        entry=2400.0,
        stop_loss=2395.0,
        take_profit=2410.0,
        confidence=0.9,
        quality_score=90.0,
        features=AgentFeatures(atr=1.2, ema_trend=1.0),
        bar_timestamp=datetime(2026, 1, 5, 8, 30),
    )


def _strong_ctx() -> JevContext:
    return JevContext(
        regime="trending",
        regime_alignment=0.5,
        session_alignment=1.0,
        volatility_fit=1.0,
        spread_quality=1.0,
    )


def test_analyst_success_returns_typed_verdict_and_price_free_request() -> None:
    http = FakeHTTP([FakeResponse(_chat_response())])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)
    proposal = _proposal()

    verdict = client.evaluate(proposal, JevContext(regime="trending"))

    assert verdict is not None
    assert verdict.source == "deepseek"
    assert verdict.proposal_id == proposal.proposal_id
    assert verdict.regime == "trending"
    assert verdict.confidence == pytest.approx(0.7)
    assert verdict.recommendation == "approve"
    assert verdict.reasons == ["Clear structure", "Aligned regime"]
    assert verdict.model == "deepseek/deepseek-v4.1-flash-1017"
    assert verdict.advisory_only is True
    assert verdict.latency_ms is not None

    assert len(http.calls) == 1
    call = http.calls[0]
    assert call["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"]["model"] == "deepseek/deepseek-v4.1-flash-1017"
    assert call["json"]["temperature"] == pytest.approx(0.1)
    assert call["json"]["max_tokens"] == 900
    assert call["json"]["reasoning"] == {"enabled": False}
    assert call["json"]["response_format"]["type"] == "json_schema"
    assert "messages" in call["json"]

    serialized_state = call["json"]["messages"][1]["content"]
    assert "entry" not in serialized_state
    assert "stop_loss" not in serialized_state
    assert "take_profit" not in serialized_state
    assert "symbol" in serialized_state


def test_analyst_includes_jev_verdict_in_state() -> None:
    http = FakeHTTP([FakeResponse(_chat_response())])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)
    proposal = _proposal()

    client.evaluate(proposal, JevContext(), jev_verdict=_jev_verdict(proposal))

    serialized_state = http.calls[0]["json"]["messages"][1]["content"]
    assert '"recommendation": "approve"' in serialized_state
    assert '"probability": 0.8' in serialized_state


def test_analyst_ignores_price_like_fields_and_unknown_keys() -> None:
    analyst = _analyst_json(entry=9999.0, stop_loss=1.0, take_profit=2.0)
    http = FakeHTTP([FakeResponse(_chat_response(analyst=analyst))])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    dumped = json.dumps(verdict.model_dump(mode="json"), default=str)
    assert "entry" not in dumped
    assert "stop_loss" not in dumped
    assert "take_profit" not in dumped


def test_analyst_parses_risk_flags_and_normalises_bad_regime() -> None:
    analyst = _analyst_json(
        regime="banana",
        risk_flags=[
            {"code": "spread_wide", "severity": "high", "detail": "Spread widening"},
            {"code": "news_soon", "severity": "low", "detail": None},
            {"code": "bad_extra", "severity": "nope", "detail": "x"},
            "ignored",
        ],
        confidence="0.55",
        conflict="mixed signals",
        missing_information=["a", "b", "c"],
    )
    http = FakeHTTP([FakeResponse(_chat_response(analyst=analyst))])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert verdict.regime == "unclear"
    assert verdict.confidence == pytest.approx(0.55)
    assert verdict.conflict == "mixed signals"
    assert [flag.code for flag in verdict.risk_flags] == [
        "spread_wide",
        "news_soon",
        "bad_extra",
    ]
    assert verdict.risk_flags[0].severity == "high"
    assert verdict.risk_flags[1].severity == "low"
    assert len(verdict.missing_information) == 3


def test_analyst_unavailable_returns_none_for_missing_key_and_disabled() -> None:
    http = FakeHTTP()
    client = AnalystClient(
        _settings(api_key=None),
        http_client=http,
        clock=lambda: 100.0,
    )
    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error == "missing_api_key"
    assert http.calls == []

    disabled = AnalystClient(
        _settings(enabled=False),
        http_client=http,
        clock=lambda: 100.0,
    )
    assert disabled.evaluate(_proposal(), JevContext()) is None
    assert disabled.last_error == "disabled"
    assert http.calls == []


def test_analyst_min_quality_skips_without_http() -> None:
    http = FakeHTTP()
    client = AnalystClient(
        _settings(min_quality=80.0),
        http_client=http,
        clock=lambda: 100.0,
    )

    assert client.evaluate(_proposal(quality=70.0), JevContext()) is None
    assert client.last_error == "below_min_quality"
    assert http.calls == []


def test_analyst_timeout_falls_back_without_retry() -> None:
    http = FakeHTTP([httpx.TimeoutException("timed out")])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error is not None
    assert client.last_error.startswith("timeout:")
    assert len(http.calls) == 1


def test_analyst_invalid_json_is_retried_once() -> None:
    bad = _chat_response(content="not json")
    http = FakeHTTP([FakeResponse(bad), FakeResponse(_chat_response())])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)

    verdict = client.evaluate(_proposal(), JevContext())

    assert verdict is not None
    assert len(http.calls) == 2


def test_analyst_invalid_json_twice_returns_none() -> None:
    bad = _chat_response(content="not json")
    http = FakeHTTP([FakeResponse(bad), FakeResponse(bad)])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is None
    assert len(http.calls) == 2


def test_analyst_non_retryable_http_error_returns_none() -> None:
    http = FakeHTTP([FakeResponse({}, status_code=400)])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is None
    assert client.last_error is not None
    assert client.last_error.startswith("http_400:")
    assert len(http.calls) == 1


def test_analyst_cache_reuses_verdict_without_http() -> None:
    http = FakeHTTP([FakeResponse(_chat_response())])
    client = AnalystClient(_settings(), http_client=http, clock=lambda: 100.0)
    proposal = _proposal()
    context = JevContext()

    first = client.evaluate(proposal, context)
    second = client.evaluate(proposal, context)

    assert first is not None
    assert second is first
    assert len(http.calls) == 1


def test_analyst_rate_limit_blocks_second_call() -> None:
    http = FakeHTTP([FakeResponse(_chat_response())])
    client = AnalystClient(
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


def test_analyst_circuit_breaker_opens_and_recovers() -> None:
    now = [0.0]
    http = FakeHTTP(
        [
            httpx.TimeoutException("one"),
            httpx.TimeoutException("two"),
            httpx.TimeoutException("three"),
        ]
    )
    client = AnalystClient(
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
    http.responses.append(FakeResponse(_chat_response()))
    recovered = client.evaluate(_proposal(), JevContext())
    assert recovered is not None
    assert len(http.calls) == 4


def test_compose_with_analyst_never_upgrades() -> None:
    proposal = _strong_proposal()
    hybrid = compose_hybrid(
        evaluate_proposal(proposal, _strong_ctx(), mode="deterministic"),
        _jev_verdict(proposal),
    )
    assert hybrid.recommendation == "approve"

    reject_analyst = AnalystVerdict(
        proposal_id=proposal.proposal_id,
        recommendation="reject",
        confidence=0.9,
        summary="Too risky.",
    )
    downgraded = compose_with_analyst(hybrid, reject_analyst)
    assert downgraded.recommendation == "reduce"
    assert downgraded.size_multiplier == pytest.approx(0.5)
    assert "analyst_downgrade:approve->reduce" in downgraded.reasons
    assert downgraded.analyst is reject_analyst

    high_flag = AnalystVerdict(
        proposal_id=proposal.proposal_id,
        recommendation="approve",
        confidence=0.9,
        risk_flags=[
            AnalystRiskFlag(code="overeager", severity="high", detail="Risk")
        ],
    )
    capped = compose_with_analyst(hybrid, high_flag)
    assert capped.recommendation == "reduce"
    assert capped.size_multiplier == pytest.approx(0.5)
    assert "analyst_high_risk:overeager" in capped.reasons

    calm = AnalystVerdict(
        proposal_id=proposal.proposal_id,
        recommendation="approve",
        confidence=0.9,
    )
    unchanged = compose_with_analyst(hybrid, calm)
    assert unchanged.recommendation == "approve"
    assert unchanged.size_multiplier == pytest.approx(1.0)
    assert "analyst_no_downgrade" in unchanged.reasons


def test_compose_with_analyst_mismatched_proposal_raises() -> None:
    hybrid = JevVerdict(
        proposal_id="a",
        source="hybrid",
        probability=0.7,
        confidence=0.6,
    )
    analyst = AnalystVerdict(proposal_id="b", recommendation="approve")
    with pytest.raises(ValueError):
        compose_with_analyst(hybrid, analyst)


def test_evaluate_hybrid_composes_jev_and_analyst() -> None:
    proposal = _strong_proposal()
    jev_http = FakeHTTP([FakeResponse(_jev_chat_response())])
    jev_client = JevClient(
        _jev_settings(),
        http_client=jev_http,
        clock=lambda: 100.0,
    )
    analyst_http = FakeHTTP([FakeResponse(_chat_response())])
    analyst_client = AnalystClient(
        _settings(),
        http_client=analyst_http,
        clock=lambda: 100.0,
    )

    verdict = evaluate_proposal(
        proposal,
        _strong_ctx(),
        mode="hybrid",
        llm_client=jev_client,
        analyst_client=analyst_client,
    )

    assert verdict.source == "hybrid"
    assert verdict.recommendation == "approve"
    assert verdict.analyst is not None
    assert verdict.analyst.source == "deepseek"
    assert verdict.model is not None
    assert "analyst_model=" in " ".join(verdict.reasons)
    assert len(jev_http.calls) == 1
    assert len(analyst_http.calls) == 1
    dumped = verdict.model_dump()
    assert "entry" not in dumped


def test_evaluate_hybrid_analyst_failure_keeps_hybrid_verdict() -> None:
    proposal = _strong_proposal()
    jev_http = FakeHTTP([FakeResponse(_jev_chat_response())])
    jev_client = JevClient(
        _jev_settings(),
        http_client=jev_http,
        clock=lambda: 100.0,
    )
    analyst_http = FakeHTTP([httpx.TimeoutException("timed out")])
    analyst_client = AnalystClient(
        _settings(),
        http_client=analyst_http,
        clock=lambda: 100.0,
    )

    verdict = evaluate_proposal(
        proposal,
        _strong_ctx(),
        mode="hybrid",
        llm_client=jev_client,
        analyst_client=analyst_client,
    )

    assert verdict.source == "hybrid"
    assert verdict.analyst is None
    assert any(
        reason.startswith("analyst_fallback:") for reason in verdict.reasons
    )


def test_evaluate_hybrid_requires_analyst_client_param() -> None:
    proposal = _strong_proposal()
    jev_http = FakeHTTP([FakeResponse(_jev_chat_response())])
    jev_client = JevClient(
        _jev_settings(),
        http_client=jev_http,
        clock=lambda: 100.0,
    )

    verdict = evaluate_proposal(
        proposal,
        _strong_ctx(),
        mode="hybrid",
        llm_client=jev_client,
    )

    assert verdict.source == "hybrid"
    assert verdict.analyst is None


def test_analyst_settings_from_env_normalises_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1/")
    monkeypatch.setenv("AGENT_ANALYST_ENABLED", "1")
    monkeypatch.setenv("AGENT_ANALYST_MODEL", "deepseek/deepseek-v4.1-flash")

    settings = AnalystSettings.from_env()

    assert settings.enabled is True
    assert settings.api_key == "env-key"
    assert settings.base_url == "https://openrouter.ai/api"
    assert settings.model == "deepseek/deepseek-v4.1-flash"


def test_analyst_client_alias_still_works() -> None:
    http = FakeHTTP([FakeResponse(_chat_response())])
    client = DeepSeekAnalystClient(_settings(), http_client=http, clock=lambda: 100.0)

    assert client.evaluate(_proposal(), JevContext()) is not None


def _jev_settings(**overrides) -> JevSettings:
    payload = {
        "api_key": "test-key",
        "min_quality": 0.0,
        "cache_ttl_sec": 60.0,
        "max_calls_per_min": 20,
    }
    payload.update(overrides)
    return JevSettings(**payload)


def _jev_chat_response() -> dict[str, Any]:
    return {
        "model": "typesafe/jev-1.14-20261014",
        "answers": {
            "recommendation": {
                "type": "choice",
                "choice": "approve",
                "confidence": 0.82,
                "probabilities": {
                    "approve": 0.8,
                    "reduce": 0.1,
                    "reject": 0.1,
                },
            },
            "setup_quality": {"type": "score", "score": 3.0},
            "direction_supported": {"type": "noul", "noul": 0.9},
            "regime_fit": {"type": "noul", "noul": 0.8},
            "execution_fit": {"type": "noul", "noul": 0.8},
            "risk_reward_ok": {"type": "noul", "noul": 0.8},
            "state_sufficient": {"type": "noul", "noul": 0.9},
        },
        "usage": {"cost": 0.00002},
    }