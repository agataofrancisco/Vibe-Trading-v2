from __future__ import annotations

from cryptography.fernet import Fernet

from backend.security import credential_store as store


def test_cloud_oauth_tokens_are_encrypted_and_read_back(monkeypatch, tmp_path) -> None:
    token_path = tmp_path / "persistent" / "ctrader-oauth.enc"
    monkeypatch.setattr(store, "_is_windows", lambda: False)
    monkeypatch.setenv("CTRADER_OAUTH_TOKEN_STORE_PATH", str(token_path))
    monkeypatch.setenv("CTRADER_OAUTH_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())

    store.store_ctrader_oauth_tokens("access-token", "refresh-token")

    assert token_path.exists()
    assert b"access-token" not in token_path.read_bytes()
    assert store.get_ctrader_secret("CTRADER_ACCESS_TOKEN", environ={}) == "access-token"
    assert store.get_ctrader_secret("CTRADER_REFRESH_TOKEN", environ={}) == "refresh-token"
