"""cTrader Open API OAuth helpers.

The callback is deliberately small: it validates a short-lived state value,
exchanges the one-minute cTrader authorisation code immediately, and stores
only tokens in Windows Credential Manager. No secret is ever returned to the
browser or written to the database.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlencode

import httpx

from backend.security.credential_store import (
    CredentialStoreError,
    get_ctrader_secret,
    write_windows_credential,
)


AUTHORIZE_URL = "https://id.ctrader.com/my/settings/openapi/grantingaccess/"
TOKEN_URL = "https://openapi.ctrader.com/apps/token"
CALLBACK_PATH = "/api/integrations/ctrader/oauth/callback"
_STATE_TTL_SECONDS = 600.0
_pending_states: dict[str, float] = {}
_state_lock = asyncio.Lock()


class CTraderOAuthError(RuntimeError):
    """Raised when an OAuth request cannot be completed safely."""


@dataclass(frozen=True)
class CTraderTokenResponse:
    access_token: str
    refresh_token: str
    expires_in: int | None


def _set_runtime_access_token(access_token: str) -> None:
    """Update the already-imported cTrader client for the next connection."""

    from backend import ctrader_client

    ctrader_client.ACCESS_TOKEN = access_token
    ctrader_client.AUTHORIZED = False


def configured_redirect_uri() -> str:
    """Return the exact registered redirect URI, failing closed if unset."""

    value = (os.getenv("CTRADER_REDIRECT_URI") or "").strip()
    if not value:
        raise CTraderOAuthError(
            "CTRADER_REDIRECT_URI is not configured. It must exactly match the URI registered in cTrader Open API."
        )
    if not value.lower().startswith("https://"):
        raise CTraderOAuthError("CTRADER_REDIRECT_URI must use HTTPS.")
    return value


async def create_authorization_url() -> tuple[str, str]:
    client_id = get_ctrader_secret("CTRADER_CLIENT_ID")
    if not client_id:
        raise CTraderOAuthError("CTRADER_CLIENT_ID is not configured.")

    state = secrets.token_urlsafe(32)
    expires_at = monotonic() + _STATE_TTL_SECONDS
    async with _state_lock:
        now = monotonic()
        _pending_states.clear() if len(_pending_states) > 100 else None
        for key, expiry in list(_pending_states.items()):
            if expiry <= now:
                _pending_states.pop(key, None)
        _pending_states[state] = expires_at

    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": configured_redirect_uri(),
            "scope": "trading",
            "product": "web",
        }
    )
    return f"{AUTHORIZE_URL}?{query}", state


async def _consume_state(state: str | None) -> None:
    if not state:
        raise CTraderOAuthError("Missing OAuth state.")
    async with _state_lock:
        expires_at = _pending_states.pop(state, None)
    if expires_at is None or expires_at <= monotonic():
        raise CTraderOAuthError("OAuth state is invalid or has expired. Start the connection again.")


async def exchange_authorization_code(code: str, state: str | None) -> CTraderTokenResponse:
    await _consume_state(state)
    if not code.strip():
        raise CTraderOAuthError("Missing cTrader authorisation code.")

    client_id = get_ctrader_secret("CTRADER_CLIENT_ID")
    client_secret = get_ctrader_secret("CTRADER_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise CTraderOAuthError("cTrader client credentials are not configured.")

    params = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": configured_redirect_uri(),
        "client_id": client_id,
        "client_secret": client_secret,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(TOKEN_URL, params=params, headers={"Accept": "application/json"})
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CTraderOAuthError("Unable to exchange the cTrader authorisation code.") from exc

    access_token = str(payload.get("accessToken") or "").strip()
    refresh_token = str(payload.get("refreshToken") or "").strip()
    if not access_token or not refresh_token or payload.get("errorCode"):
        raise CTraderOAuthError("cTrader did not return valid access and refresh tokens.")

    try:
        write_windows_credential("CTRADER_ACCESS_TOKEN", access_token)
        write_windows_credential("CTRADER_REFRESH_TOKEN", refresh_token)
    except (CredentialStoreError, OSError, ValueError) as exc:
        raise CTraderOAuthError("Unable to store cTrader tokens securely.") from exc

    # The existing client reads credentials during import. Update its in-memory
    # token too, so the next authorised connection does not require a restart.
    _set_runtime_access_token(access_token)
    expires = payload.get("expiresIn")
    return CTraderTokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=int(expires) if isinstance(expires, (int, float, str)) and str(expires).isdigit() else None,
    )
