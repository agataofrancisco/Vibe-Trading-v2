"""Tests for operator controls auth module (harden-operator-controls-and-observability)."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from backend.api.auth import (
    AuthIdentity,
    is_development,
    is_production,
    require_admin,
    require_mutation,
    require_role,
)
from backend.services.model_intelligence import compute_source_hash


def test_is_production_true(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("TRADEAGENT_ENV", raising=False)
    assert is_production() is True


def test_is_production_false(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("TRADEAGENT_ENV", raising=False)
    assert is_production() is False


def test_is_development_true(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("TRADEAGENT_ENV", raising=False)
    assert is_development() is True


def test_auth_identity_creation():
    identity = AuthIdentity(
        user_id="user-1",
        role="admin",
        request_id="req-123",
        authenticated_at=datetime(2026, 11, 26, 10, 0, tzinfo=UTC),
        auth_method="api-key",
        is_production=True,
        is_development=False,
    )
    assert identity.user_id == "user-1"
    assert identity.role == "admin"
    assert identity.request_id == "req-123"


def test_role_rank():
    from backend.api.auth import role_rank

    assert role_rank("viewer") < role_rank("research") < role_rank("operator") < role_rank("admin")
    assert role_rank("unknown") == -1


def test_has_role():
    from backend.api.auth import has_role

    assert has_role("admin", "viewer") is True
    assert has_role("operator", "operator") is True
    assert has_role("viewer", "operator") is False
    assert has_role("viewer", "admin") is False


def test_require_admin_allows_admin():
    identity = AuthIdentity(
        user_id="u",
        role="admin",
        request_id="r",
        authenticated_at=datetime.now(UTC).replace(tzinfo=None),
        auth_method="api-key",
        is_production=False,
        is_development=True,
    )
    result = require_admin()(identity)
    assert result.role == "admin"


def test_require_admin_denies_viewer():
    identity = AuthIdentity(
        user_id="u",
        role="viewer",
        request_id="r",
        authenticated_at=datetime.now(UTC).replace(tzinfo=None),
        auth_method="api-key",
        is_production=False,
        is_development=True,
    )
    with pytest.raises(Exception):
        require_admin()(identity)


def test_require_mutation_allows_operator():
    identity = AuthIdentity(
        user_id="u",
        role="operator",
        request_id="r",
        authenticated_at=datetime.now(UTC).replace(tzinfo=None),
        auth_method="api-key",
        is_production=False,
        is_development=True,
    )
    result = require_mutation()(identity)
    assert result.role == "operator"


def test_require_mutation_denies_viewer():
    identity = AuthIdentity(
        user_id="u",
        role="viewer",
        request_id="r",
        authenticated_at=datetime.now(UTC).replace(tzinfo=None),
        auth_method="api-key",
        is_production=False,
        is_development=True,
    )
    with pytest.raises(Exception):
        require_mutation()(identity)


def test_require_role_unknown_role():
    identity = AuthIdentity(
        user_id="u",
        role="unknown",
        request_id="r",
        authenticated_at=datetime.now(UTC).replace(tzinfo=None),
        auth_method="none",
        is_production=False,
        is_development=True,
    )
    with pytest.raises(Exception):
        require_role("viewer")(identity)


def test_compute_source_hash_deterministic():
    assert compute_source_hash("a", "b") == compute_source_hash("a", "b")
    assert compute_source_hash("a", "b") != compute_source_hash("a", "c")
