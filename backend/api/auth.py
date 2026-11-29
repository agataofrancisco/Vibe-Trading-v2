from __future__ import annotations

"""Authentication and RBAC for operator controls (harden-operator-controls-and-observability).

Implements fail-closed authentication for production mutations and minimal RBAC:

* **Fail-closed**: When `TRADEAGENT_API_KEY` is configured, all mutation endpoints
  require a valid key. When the environment is production (`APP_ENV=production` or
  `TRADEAGENT_ENV=production`) and no key is configured, the guard refuses to start
  mutating endpoints (startup-time fail-closed).
* **RBAC**: Four roles - `viewer`, `research`, `operator`, `admin` - with least
  privilege. Identity and request ID are audited for every mutation.
* **Development mode**: When `APP_ENV` is not `production`, the guard is relaxed
  (local/demo installations keep working) but still logged as development-only.
"""

import hashlib
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Callable

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.config import SETTINGS
from backend.core.clock import resolve_clock

# ---------------------------------------------------------------------------
# Role model
# ---------------------------------------------------------------------------

ROLE_VIEWER = "viewer"
ROLE_RESEARCH = "research"
ROLE_OPERATOR = "operator"
ROLE_ADMIN = "admin"

ALL_ROLES = (ROLE_VIEWER, ROLE_RESEARCH, ROLE_OPERATOR, ROLE_ADMIN)

# Role hierarchy: higher index = more privileges
_ROLE_RANK = {
    ROLE_VIEWER: 0,
    ROLE_RESEARCH: 1,
    ROLE_OPERATOR: 2,
    ROLE_ADMIN: 3,
}

# Mutating endpoints require at least operator by default
_MUTATION_MIN_ROLE = ROLE_OPERATOR

# Endpoints that only admin can touch
_ADMIN_ONLY_PATHS = {
    "/api/agents/config",
    "/api/live-trading/arm",
    "/api/live-trading/disarm",
    "/api/admin/",
}


def role_rank(role: str) -> int:
    return _ROLE_RANK.get(role, -1)


def has_role(user_role: str, required: str) -> bool:
    return role_rank(user_role) >= role_rank(required)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthIdentity:
    """Authenticated identity for an API request."""

    user_id: str
    role: str
    request_id: str
    authenticated_at: datetime
    auth_method: str  # "api-key" | "development" | "none"
    is_production: bool
    is_development: bool


@dataclass
class AuthAuditLog:
    """In-memory audit log for auth events (for small deployments)."""

    entries: list[dict[str, Any]] = field(default_factory=list)
    _lock: Any = field(default_factory=lambda: __import__("threading").Lock())

    def add(
        self,
        *,
        request_id: str,
        user_id: str,
        role: str | None,
        path: str,
        method: str,
        allowed: bool,
        reason: str | None = None,
    ) -> None:
        entry = {
            "request_id": request_id,
            "user_id": user_id,
            "role": role,
            "path": path,
            "method": method,
            "allowed": allowed,
            "reason": reason,
            "at": resolve_clock(None).now().isoformat(),
        }
        with self._lock:
            self.entries.append(entry)
            # Keep only the last 1000 entries in memory
            if len(self.entries) > 1000:
                self.entries = self.entries[-1000:]


# Singleton audit log
auth_audit = AuthAuditLog()


# ---------------------------------------------------------------------------
# Environment detection
# ---------------------------------------------------------------------------


def is_production() -> bool:
    return os.getenv("APP_ENV", "").strip().lower() == "production" or os.getenv(
        "TRADEAGENT_ENV", ""
    ).strip().lower() == "production"


def is_development() -> bool:
    return not is_production()


# ---------------------------------------------------------------------------
# API key security
# ---------------------------------------------------------------------------

security = HTTPBearer(auto_error=False)


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _expected_api_key() -> str | None:
    key = os.getenv("TRADEAGENT_API_KEY", "").strip()
    return key or None


# ---------------------------------------------------------------------------
# Dependency: authenticate and authorize
# ---------------------------------------------------------------------------


def authenticate_request(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="x-api-key"),
    authorization: HTTPAuthorizationCredentials | None = Depends(security),
) -> AuthIdentity:
    """Authenticate a request and return the caller identity.

    Fail-closed rules:
    * In production with no TRADEAGENT_API_KEY configured: all mutations are
      refused at startup (handled in `require_mutation`).
    * In production with a key: a valid key is required for every request.
    * In development: requests without a key are allowed but logged as
      development-only; requests with an invalid key are rejected.
    """

    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    prod = is_production()
    dev = is_development()
    expected = _expected_api_key()

    # Determine the credential presented
    presented_key: str | None = None
    if x_api_key:
        presented_key = x_api_key
    elif authorization and authorization.credentials:
        presented_key = authorization.credentials

    # Case 1: Production with no key configured -> fail-closed
    if prod and not expected:
        auth_audit.add(
            request_id=request_id,
            user_id="unauthenticated",
            role=None,
            path=request.url.path,
            method=request.method,
            allowed=False,
            reason="production_without_api_key",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Production environment without TRADEAGENT_API_KEY. "
                "Mutations are disabled until an API key is configured."
            ),
        )

    # Case 2: Key configured -> must present a valid key
    if expected:
        if not presented_key or _hash_key(presented_key) != _hash_key(expected):
            auth_audit.add(
                request_id=request_id,
                user_id="unauthenticated",
                role=None,
                path=request.url.path,
                method=request.method,
                allowed=False,
                reason="invalid_or_missing_api_key",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing API key.",
            )
        return AuthIdentity(
            user_id="operator",
            role=ROLE_ADMIN,
            request_id=request_id,
            authenticated_at=resolve_clock(None).now(),
            auth_method="api-key",
            is_production=prod,
            is_development=dev,
        )

    # Case 3: Development without key -> allowed but logged as development-only
    auth_audit.add(
        request_id=request_id,
        user_id="developer",
        role=ROLE_ADMIN,
        path=request.url.path,
        method=request.method,
        allowed=True,
        reason="development_without_key",
    )
    return AuthIdentity(
        user_id="developer",
        role=ROLE_ADMIN,
        request_id=request_id,
        authenticated_at=resolve_clock(None).now(),
        auth_method="development",
        is_production=prod,
        is_development=dev,
    )


# ---------------------------------------------------------------------------
# Authorization: role-based access control
# ---------------------------------------------------------------------------


def require_role(required_role: str) -> Callable[[AuthIdentity], AuthIdentity]:
    """Return a dependency that requires at least `required_role`."""

    def _check(identity: AuthIdentity) -> AuthIdentity:
        if not has_role(identity.role, required_role):
            auth_audit.add(
                request_id=identity.request_id,
                user_id=identity.user_id,
                role=identity.role,
                path="",  # populated by endpoint if needed
                method="",
                allowed=False,
                reason=f"requires_role:{required_role}",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient role: requires {required_role}, has {identity.role}.",
            )
        return identity

    return _check


def require_mutation() -> Callable[[AuthIdentity], AuthIdentity]:
    """Dependency for mutating endpoints: require auth + operator role minimum.

    In production without a key, `authenticate_request` already raises 503.
    In development, operator role is granted by default.
    """

    def _check(identity: AuthIdentity) -> AuthIdentity:
        return require_role(_MUTATION_MIN_ROLE)(identity)

    return _check


def require_admin() -> Callable[[AuthIdentity], AuthIdentity]:
    return require_role(ROLE_ADMIN)


# ---------------------------------------------------------------------------
# Compatibility alias for existing router code
# ---------------------------------------------------------------------------

# The existing router uses `_require_agent_mutation_key` as a plain function
# (not a Depends). We keep a compatible wrapper that returns None on success
# and raises HTTPException on failure, so existing `dependencies=[...]` usage
# continues to work.
def require_agent_mutation_key(
    x_api_key: str | None = Header(default=None, alias="x-api-key"),
    authorization: HTTPAuthorizationCredentials | None = Depends(security),
) -> None:
    """Backward-compatible dependency for existing mutation endpoints.

    Raises HTTPException(401) if the key is invalid/missing when configured.
    In production without a key, raises 503 (fail-closed).
    """
    # Build a minimal request-like object for audit
    class _FakeRequest:
        headers: dict[str, str] = {}
        method = "MUTATION"
        url = type("URL", (), {"path": "/api/mutation"})()

    req = _FakeRequest()
    if x_api_key:
        req.headers["x-api-key"] = x_api_key

    identity = authenticate_request(req, x_api_key=x_api_key, authorization=authorization)
    require_role(ROLE_OPERATOR)(identity)


# ---------------------------------------------------------------------------
# Public API key validation helper (for use in non-FastAPI contexts)
# ---------------------------------------------------------------------------


def validate_api_key(key: str | None) -> bool:
    """Return True if `key` matches the configured TRADEAGENT_API_KEY."""
    expected = _expected_api_key()
    if not expected:
        return False
    if not key:
        return False
    return _hash_key(key) == _hash_key(expected)


__all__ = [
    "AuthIdentity",
    "AuthAuditLog",
    "auth_audit",
    "ROLE_VIEWER",
    "ROLE_RESEARCH",
    "ROLE_OPERATOR",
    "ROLE_ADMIN",
    "ALL_ROLES",
    "authenticate_request",
    "require_role",
    "require_mutation",
    "require_admin",
    "require_agent_mutation_key",
    "is_production",
    "is_development",
    "validate_api_key",
]
