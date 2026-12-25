"""Idempotent refresh-token rotation with concurrent-tab reuse grace window."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
from typing import Optional

import redis.asyncio as aioredis
from cryptography.fernet import Fernet, InvalidToken
from redis.exceptions import RedisError

from backend.config import settings
from backend.core.auth.base import AuthToken
from backend.models.access.users import User

logger = logging.getLogger(__name__)

# Refresh rotation record, keyed by the hash of the refresh token being
# rotated. Two tabs share one cookie jar, and their access tokens expire in
# the same second, so both refresh with the same refresh token at once. A
# strict rotate-once rule answered the slower tab with 401 and cleared the
# cookies the faster tab had just received, signing the person out in every
# tab mid-write. The record makes rotation idempotent for a short window: the
# first caller claims it ("pending") and rotates, then replaces the claim with
# the sealed successor pair. Any caller presenting the same token inside the
# window receives that same pair, so the session keeps one lineage. A refused
# rotation deletes the claim, and waiters read that as refusal.
_ROTATION_PREFIX = "refresh_rotation:"
REFRESH_REUSE_GRACE_SECONDS = 30
_ROTATION_PENDING = "pending"
# How long a concurrent caller waits for the rotating caller to publish the
# successor. Rotation is one user lookup and two Redis writes.
_SUCCESSOR_WAIT_SECONDS = 5.0
_SUCCESSOR_POLL_SECONDS = 0.05


def _successor_cipher(refresh_token_str: str) -> Fernet:
    """Cipher for the successor pair, keyed by the auth key and the rotated token.

    Reading a successor out of Redis needs both the server's auth key and the
    refresh token it replaced, so the record is useless to a Redis reader who
    does not already hold that token.
    """
    digest = hmac.new(
        settings.effective_auth_signing_key.encode(),
        f"refresh-successor:{refresh_token_str}".encode(),
        hashlib.sha256,
    ).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


async def _rotated_successor(
    r: aioredis.Redis, key: str, refresh_token_str: str
) -> Optional[AuthToken]:
    """The pair this token was rotated into inside the grace window, if any."""
    from backend.core.auth import tokens

    wait_seconds = getattr(tokens, "_SUCCESSOR_WAIT_SECONDS", _SUCCESSOR_WAIT_SECONDS)
    poll_seconds = getattr(tokens, "_SUCCESSOR_POLL_SECONDS", _SUCCESSOR_POLL_SECONDS)
    for _ in range(max(1, int(wait_seconds / poll_seconds))):
        record = await r.get(key)
        if record != _ROTATION_PENDING:
            break
        await asyncio.sleep(poll_seconds)
    else:
        logger.warning("Concurrent refresh rotation did not settle in time; refusing refresh")
        return None
    if record is None:
        return None
    try:
        successor = AuthToken.model_validate_json(
            _successor_cipher(refresh_token_str).decrypt(record.encode())
        )
    except (InvalidToken, ValueError):
        logger.warning("Refresh rotation record did not decrypt; refusing refresh")
        return None
    # A successor signed out (logout, device revocation) inside the window
    # stays signed out: replaying its parent must not resurrect it.
    if await tokens.is_revoked(successor.refresh_token):
        return None
    return successor


def _active_user(
    user_id: str, session_factory, *, refresh_token_hash: Optional[str] = None
) -> Optional[User]:
    from sqlmodel import col, select

    from backend.models.access.sessions import AuthSession

    with session_factory() as session:
        if refresh_token_hash is not None:
            auth_session = session.exec(
                select(AuthSession).where(
                    col(AuthSession.refresh_token_hash) == refresh_token_hash
                )
            ).first()
            if auth_session is not None and auth_session.revoked_at is not None:
                return None
        statement = select(User).where(
            User.id == user_id,
            User.is_active == True,  # noqa: E712
        )
        return session.exec(statement).first()


async def _rotate(refresh_token_str: str, user_id: str, session_factory) -> Optional[AuthToken]:
    """Revoke ``refresh_token_str`` and issue its successor pair, or refuse.

    The revocation check stays here, not only in the claim: a token signed
    out by logout has no rotation record, so the claim succeeds for it.
    """
    from backend.core.auth import tokens

    if await tokens.is_revoked(refresh_token_str):
        return None
    # Off the event loop: callers waiting on this rotation poll on the same loop.
    user = await asyncio.to_thread(
        _active_user,
        user_id,
        session_factory,
        refresh_token_hash=tokens.token_hash(refresh_token_str),
    )
    if user is None:
        return None

    ttl = int(settings.refresh_token_expire_days * 86400)
    try:
        await tokens.revoke_token(refresh_token_str, ttl)
    except tokens.RedisRevocationUnavailable:
        # Cannot persist revocation — refusing to issue a fresh
        # pair so the old refresh token doesn't coexist with new
        # tokens. The user re-authenticates after Redis recovers.
        return None

    return tokens.issue_token_pair(user)


async def refresh_token_pair(refresh_token_str: str, session_factory) -> Optional[AuthToken]:
    """Validate a refresh token, revoke it, and issue a new pair.

    Rotation is idempotent for ``REFRESH_REUSE_GRACE_SECONDS``: a caller
    presenting a token another caller rotated inside that window receives
    the same successor pair rather than a 401 (see ``_ROTATION_PREFIX``).
    Outside the window a rotated token is refused as before.

    Returns ``None`` if Redis is unavailable for the revocation step —
    issuing a fresh pair without revoking the old token would leave
    two refresh tokens live for the same session, which is a token-
    replay vector. Caller (``/auth/refresh``) returns 401 when this
    happens; the user re-authenticates, which is the safe degraded
    behaviour during a Redis outage.
    """
    from backend.core.auth import tokens

    payload = tokens.decode_auth_token(refresh_token_str)
    if payload is None or payload.get("type") != "refresh":
        return None

    user_id = payload["sub"]
    token_iat = int(payload.get("iat", 0))
    # Mirror ``validate_access_token``'s bulk-revocation gate. Checked before
    # the rotation record too, so a revoke-all also ends the grace window.
    min_iat = await tokens._get_user_min_iat(user_id)
    if min_iat and token_iat < min_iat:
        return None

    key = f"{_ROTATION_PREFIX}{tokens.token_hash(refresh_token_str)}"
    try:
        r = await tokens.get_redis()
        claimed = await r.set(key, _ROTATION_PENDING, ex=REFRESH_REUSE_GRACE_SECONDS, nx=True)
        if not claimed:
            return await _rotated_successor(r, key, refresh_token_str)
        successor = await _rotate(refresh_token_str, user_id, session_factory)
        if successor is None:
            await r.delete(key)
            return None
        sealed = _successor_cipher(refresh_token_str).encrypt(successor.model_dump_json().encode())
        await r.set(key, sealed.decode(), ex=REFRESH_REUSE_GRACE_SECONDS, xx=True)
        return successor
    except RedisError:
        logger.warning("Redis unavailable during refresh rotation; refusing refresh")
        return None
