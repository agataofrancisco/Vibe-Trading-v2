"""cTrader Open API OAuth helpers.

The callback is deliberately small: it validates a short-lived state value,
exchanges the one-minute cTrader authorisation code immediately, and stores
only tokens in Windows Credential Manager. No secret is ever returned to the
browser or written to the database.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from time import time
from urllib.parse import urlencode

import httpx

from backend.security.credential_store import (
    CredentialStoreError,
    get_ctrader_secret,
    store_ctrader_oauth_tokens,
)


AUTHORIZE_URL = "https://id.ctrader.com/my/settings/openapi/grantingaccess/"
TOKEN_URL = "https://openapi.ctrader.com/apps/token"
CALLBACK_PATH = "/api/integrations/ctrader/oauth/callback"
_STATE_TTL_SECONDS = 600.0


class CTraderOAuthError(RuntimeError):
    """Raised when an OAuth request cannot be completed safely."""


@dataclass(frozen=True)
class CTraderTokenResponse:
    access_token: str
    refresh_token: str
    expires_in: int | None


def _set_runtime_access_token(access_token: str) -> None:
    """Update and re-authorize the already-running cTrader transport."""

    from backend import ctrader_client

    ctrader_client.ACCESS_TOKEN = access_token
    ctrader_client.AUTHORIZED = False
    account_id = getattr(ctrader_client, "ACCOUNT_ID", None)
    host_type = getattr(ctrader_client, "HOST_TYPE", None)
    if account_id and host_type and bool(getattr(ctrader_client.reactor, "running", False)):
        # switch_account is thread-safe and sends a fresh account-auth request
        # when its client is connected; otherwise it starts/reuses the service.
        ctrader_client.switch_account(int(account_id), str(host_type))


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


def _state_secret() -> bytes:
    secret = (os.getenv("CTRADER_OAUTH_STATE_SECRET") or "").strip()
    if len(secret) < 32:
        raise CTraderOAuthError("CTRADER_OAUTH_STATE_SECRET must be configured with at least 32 random characters.")
    return secret.encode("utf-8")


def _new_signed_state() -> str:
    payload = f"{int(time())}.{secrets.token_urlsafe(24)}".encode("ascii")
    signature = hmac.new(_state_secret(), payload, hashlib.sha256).digest()
    return f"{payload.decode('ascii')}.{base64.urlsafe_b64encode(signature).decode('ascii').rstrip('=')}"


async def create_authorization_url() -> tuple[str, str]:
    client_id = get_ctrader_secret("CTRADER_CLIENT_ID")
    if not client_id:
        raise CTraderOAuthError("CTRADER_CLIENT_ID is not configured.")

    state = _new_signed_state()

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
    try:
        issued_at, nonce, signature = state.split(".", 2)
        payload = f"{int(issued_at)}.{nonce}".encode("ascii")
        expected = hmac.new(_state_secret(), payload, hashlib.sha256).digest()
        supplied = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        is_valid = hmac.compare_digest(expected, supplied)
    except (ValueError, UnicodeEncodeError, binascii.Error):
        is_valid = False
        issued_at = "0"
    if not is_valid or time() - int(issued_at) > _STATE_TTL_SECONDS or time() < int(issued_at) - 60:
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
        store_ctrader_oauth_tokens(access_token, refresh_token)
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


async def refresh_access_token_if_available() -> bool:
    """Rotate cTrader OAuth tokens when a prior OAuth grant exists.

    cTrader permits refresh before expiry. Calling this on boot and periodically
    avoids a 30-day access-token expiry becoming a trading outage.
    """

    refresh_token = get_ctrader_secret("CTRADER_REFRESH_TOKEN")
    if not refresh_token:
        return False
    client_id = get_ctrader_secret("CTRADER_CLIENT_ID")
    client_secret = get_ctrader_secret("CTRADER_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise CTraderOAuthError("cTrader client credentials are not configured.")

    params = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(TOKEN_URL, params=params, headers={"Accept": "application/json"})
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CTraderOAuthError("Unable to refresh the cTrader access token.") from exc

    access_token = str(payload.get("accessToken") or "").strip()
    next_refresh_token = str(payload.get("refreshToken") or "").strip()
    if not access_token or not next_refresh_token or payload.get("errorCode"):
        raise CTraderOAuthError("cTrader did not return valid refreshed tokens.")
    try:
        store_ctrader_oauth_tokens(access_token, next_refresh_token)
    except (CredentialStoreError, OSError, ValueError) as exc:
        raise CTraderOAuthError("Unable to store refreshed cTrader tokens securely.") from exc
    _set_runtime_access_token(access_token)
    return True
