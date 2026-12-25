"""Purpose separation for login and long-lived workspace JWTs."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

from backend.config import settings
from backend.core.auth import tokens
from backend.core.auth.webauthn_passkey import (
    _AUTHENTICATION_TOKEN_TYPE,
    _decode_challenge_jwt,
    _issue_challenge_jwt,
)
from backend.core.wopi.tokens import mint_session_token, verify_session_token
from backend.models.access.users import User

pytestmark = pytest.mark.unit

_OLD_AUTH_KEY = "sentinel-old-auth-signing-key-for-test-only"
_NEW_AUTH_KEY = "sentinel-new-auth-signing-key-for-test-only"


def _user() -> User:
    return User(
        id=uuid.uuid4(),
        email="auth-key-cutover@example.test",
        display_name="Auth Key Cutover",
        hashed_password="not-used",
        is_active=True,
        is_admin=False,
    )


def _webauthn_challenge() -> str:
    return _issue_challenge_jwt(
        token_type=_AUTHENTICATION_TOKEN_TYPE,
        user_id=uuid.uuid4(),
        challenge=b"auth-signing-key-cutover",
        rp_id="example.test",
        origin="https://example.test",
    )


@pytest.mark.asyncio
async def test_auth_key_cutover_rejects_old_access_and_refresh_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_signing_key", _OLD_AUTH_KEY)
    old_pair = tokens.issue_token_pair(_user())

    monkeypatch.setattr(settings, "auth_signing_key", _NEW_AUTH_KEY)
    new_pair = tokens.issue_token_pair(_user())
    monkeypatch.setattr(tokens, "is_revoked", AsyncMock(return_value=False))
    monkeypatch.setattr(tokens, "_get_user_min_iat", AsyncMock(return_value=0))
    monkeypatch.setattr(tokens, "_is_idle_expired", AsyncMock(return_value=False))
    monkeypatch.setattr(tokens, "_stamp_activity", AsyncMock())

    assert await tokens.validate_access_token(old_pair.access_token) is None
    assert (
        await tokens.refresh_token_pair(
            old_pair.refresh_token,
            lambda: pytest.fail("old refresh token reached the database"),
        )
        is None
    )
    assert await tokens.validate_access_token(new_pair.access_token) is not None
    assert tokens.decode_auth_token(new_pair.refresh_token)["type"] == "refresh"


def test_webauthn_challenge_uses_auth_key_without_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_signing_key", _OLD_AUTH_KEY)
    old_challenge = _webauthn_challenge()

    monkeypatch.setattr(settings, "auth_signing_key", _NEW_AUTH_KEY)
    new_challenge = _webauthn_challenge()

    assert (
        _decode_challenge_jwt(
            old_challenge,
            expected_type=_AUTHENTICATION_TOKEN_TYPE,
        )
        is None
    )
    assert (
        _decode_challenge_jwt(
            new_challenge,
            expected_type=_AUTHENTICATION_TOKEN_TYPE,
        )
        is not None
    )


def test_wopi_session_survives_auth_key_cutover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_signing_key", _OLD_AUTH_KEY)
    token = mint_session_token(
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        mode="write",
        user_friendly_name="Active editor",
    )

    monkeypatch.setattr(settings, "auth_signing_key", _NEW_AUTH_KEY)

    assert verify_session_token(token) is not None
    assert tokens.decode_auth_token(token) is None


@pytest.mark.asyncio
async def test_wopi_token_is_not_accepted_as_access_token_before_cutover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_signing_key", None)
    token = mint_session_token(
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        mode="read",
        user_friendly_name="Read-only editor",
    )
    monkeypatch.setattr(tokens, "is_revoked", AsyncMock(return_value=False))

    assert await tokens.validate_access_token(token) is None
