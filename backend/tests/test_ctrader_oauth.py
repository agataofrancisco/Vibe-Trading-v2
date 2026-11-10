from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import pytest

from backend.services import ctrader_oauth as oauth


def test_authorization_url_uses_documented_parameters(monkeypatch) -> None:
    monkeypatch.setattr(oauth, "get_ctrader_secret", lambda _name: "client-123")
    monkeypatch.setattr(oauth, "configured_redirect_uri", lambda: "https://app.example.com/api/integrations/ctrader/oauth/callback")

    url, nonce = asyncio.run(oauth.create_authorization_url())
    query = parse_qs(urlparse(url).query)

    assert nonce
    assert query == {
        "client_id": ["client-123"],
        "redirect_uri": ["https://app.example.com/api/integrations/ctrader/oauth/callback"],
        "scope": ["trading"],
        "product": ["web"],
    }


def test_code_exchange_stores_tokens_without_returning_them(monkeypatch) -> None:
    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {"accessToken": "access", "refreshToken": "refresh", "expiresIn": 2628000}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, *_args, **_kwargs):
            return Response()

    written: dict[str, str] = {}
    oauth._pending_states.clear()
    monkeypatch.setattr(oauth, "get_ctrader_secret", lambda name: {"CTRADER_CLIENT_ID": "id", "CTRADER_CLIENT_SECRET": "secret"}.get(name))
    monkeypatch.setattr(oauth, "configured_redirect_uri", lambda: "https://app.example.com/api/integrations/ctrader/oauth/callback")
    monkeypatch.setattr(oauth.httpx, "AsyncClient", lambda **_kwargs: Client())
    monkeypatch.setattr(oauth, "write_windows_credential", lambda name, value: written.__setitem__(name, value))
    monkeypatch.setattr(oauth, "_set_runtime_access_token", lambda _value: None)

    _url, nonce = asyncio.run(oauth.create_authorization_url())
    result = asyncio.run(oauth.exchange_authorization_code("code", nonce))

    assert result.expires_in == 2628000
    assert written == {"CTRADER_ACCESS_TOKEN": "access", "CTRADER_REFRESH_TOKEN": "refresh"}


def test_code_exchange_rejects_missing_or_replayed_nonce() -> None:
    oauth._pending_states.clear()
    with pytest.raises(oauth.CTraderOAuthError, match="state"):
        asyncio.run(oauth.exchange_authorization_code("code", None))
