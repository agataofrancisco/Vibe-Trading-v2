import asyncio
import json

from app.ai.explanation import ExplanationRequest, build_fallback
from app.ai.openrouter import OpenRouterClient
from app.core.config import Settings
from app.main import create_app


def test_configured_openrouter_response_is_validated_and_tagged(monkeypatch) -> None:
    app = create_app()
    packet = app.state.repository.evidence_packet("angola-southern-drought-candidate", "Cunene")
    request = ExplanationRequest(region="Cunene", audience="scientist")
    expected = build_fallback(packet, request)
    response_body = expected.model_dump() if hasattr(expected, "model_dump") else expected.dict()
    response_body["mode"] = "llm"
    response_body["provider"] = "test/provider"
    captured: dict = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": json.dumps(response_body)}}]}

    class FakeClient:
        def __init__(self, **kwargs):
            captured["timeout"] = kwargs["timeout"]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            captured.update(url=url, headers=headers, payload=json)
            return FakeResponse()

    import app.ai.openrouter as module

    monkeypatch.setattr(module.httpx, "AsyncClient", FakeClient)
    settings = Settings(
        app_version="0.1.0",
        cors_origins=["http://localhost:5173"],
        openrouter_api_key="test-secret",
        openrouter_model="test/provider",
        openrouter_base_url="https://openrouter.example/api/v1",
        openrouter_timeout_seconds=4,
        app_url="http://localhost:5173",
        app_name="Lunar Eyes Test",
    )
    result = asyncio.run(OpenRouterClient(settings).explain(packet, request))

    assert result.mode == "llm"
    assert result.provider == "test/provider"
    assert result.grounded is True
    assert captured["url"].endswith("/chat/completions")
    assert captured["headers"]["Authorization"] == "Bearer test-secret"
    assert captured["payload"]["response_format"]["type"] == "json_schema"
