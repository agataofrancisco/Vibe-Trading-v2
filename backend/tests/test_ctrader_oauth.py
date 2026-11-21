from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import pytest

from backend.services import ctrader_oauth as oauth


def _configure_state_secret(monkeypatch) -> None:
    monkeypatch.setenv("CTRADER_OAUTH_STATE_SECRET", "a" * 48)


def test_authorization_url_uses_documented_parameters(monkeypatch) -> None:
    _configure_state_secret(monkeypatch)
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

    _configure_state_secret(monkeypatch)
    written: dict[str, str] = {}
    monkeypatch.setattr(oauth, "get_ctrader_secret", lambda name: {"CTRADER_CLIENT_ID": "id", "CTRADER_CLIENT_SECRET": "secret"}.get(name))
    monkeypatch.setattr(oauth, "configured_redirect_uri", lambda: "https://app.example.com/api/integrations/ctrader/oauth/callback")
    monkeypatch.setattr(oauth.httpx, "AsyncClient", lambda **_kwargs: Client())
    monkeypatch.setattr(oauth, "store_ctrader_oauth_tokens", lambda access, refresh: written.update(access=access, refresh=refresh))
    monkeypatch.setattr(oauth, "_set_runtime_access_token", lambda _value: None)

    _url, nonce = asyncio.run(oauth.create_authorization_url())
    result = asyncio.run(oauth.exchange_authorization_code("code", nonce))

    assert result.expires_in == 2628000
    assert written == {"access": "access", "refresh": "refresh"}


def test_code_exchange_rejects_missing_or_tampered_state(monkeypatch) -> None:
    _configure_state_secret(monkeypatch)
    with pytest.raises(oauth.CTraderOAuthError, match="state"):
        asyncio.run(oauth.exchange_authorization_code("code", None))

    state = oauth._new_signed_state()
    with pytest.raises(oauth.CTraderOAuthError, match="state"):
        asyncio.run(oauth.exchange_authorization_code("code", state + "tampered"))


def test_signed_state_expires(monkeypatch) -> None:
    _configure_state_secret(monkeypatch)
    monkeypatch.setattr(oauth, "time", lambda: 1_000.0)
    state = oauth._new_signed_state()
    monkeypatch.setattr(oauth, "time", lambda: 1_000.0 + oauth._STATE_TTL_SECONDS + 1)

    with pytest.raises(oauth.CTraderOAuthError, match="expired"):
        asyncio.run(oauth._consume_state(state))


def test_refresh_rotates_and_persists_both_tokens(monkeypatch) -> None:
    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return {"accessToken": "new-access", "refreshToken": "new-refresh"}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, *_args, **_kwargs):
            return Response()

    saved: dict[str, str] = {}
    monkeypatch.setattr(
        oauth,
        "get_ctrader_secret",
        lambda name: {
            "CTRADER_REFRESH_TOKEN": "old-refresh",
            "CTRADER_CLIENT_ID": "id",
            "CTRADER_CLIENT_SECRET": "secret",
        }.get(name),
    )
    monkeypatch.setattr(oauth.httpx, "AsyncClient", lambda **_kwargs: Client())
    monkeypatch.setattr(oauth, "store_ctrader_oauth_tokens", lambda access, refresh: saved.update(access=access, refresh=refresh))
    monkeypatch.setattr(oauth, "_set_runtime_access_token", lambda _value: None)

    assert asyncio.run(oauth.refresh_access_token_if_available()) is True
    assert saved == {"access": "new-access", "refresh": "new-refresh"}
