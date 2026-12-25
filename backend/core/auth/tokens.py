"""
Shared JWT token utilities used by both LocalAuthProvider and OIDCAuthProvider.

Handles token creation, decoding, revocation (via Redis), and issuing
access/refresh token pairs for authenticated users.
"""

import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
import redis.asyncio as aioredis
from redis.exceptions import RedisError

from backend.config import settings
from backend.core.auth.base import AuthToken, AuthUser
from backend.core.auth.refresh_rotation import (
    _SUCCESSOR_POLL_SECONDS as _SUCCESSOR_POLL_SECONDS,
)
from backend.core.auth.refresh_rotation import (
    _SUCCESSOR_WAIT_SECONDS as _SUCCESSOR_WAIT_SECONDS,
)
from backend.core.auth.refresh_rotation import (
    REFRESH_REUSE_GRACE_SECONDS as REFRESH_REUSE_GRACE_SECONDS,
)
from backend.core.auth.refresh_rotation import (
    refresh_token_pair as refresh_token_pair,
)
from backend.models.access.users import User

logger = logging.getLogger(__name__)


class RedisRevocationUnavailable(RuntimeError):
    """Raised when a write to the revocation store fails.

    Surfaced from ``revoke_token`` and ``revoke_all_sessions_for_user``
    so callers (logout endpoints, admin "revoke all sessions" actions)
    can return a 503 instead of silently telling the user they've been
    signed out. The previous behaviour caught every exception and
    logged at error — admins thought the revoke succeeded while their
    target's token continued to validate for the full TTL.
    """


_redis: aioredis.Redis | None = None
_REVOKED_PREFIX = "revoked:"
# Per-user "minimum acceptable issued-at". Tokens with iat < this value
# are rejected. Setting it to now() invalidates every active session for
# the user in one Redis write — the operational lever for compromised
# accounts that doesn't require enumerating outstanding tokens.
_USER_REVOKED_AFTER_PREFIX = "user_revoked_after:"
# Per-token "last activity" timestamp. Used by the idle-timeout gate so
# a long JWT exp can still log out a user who walks away from their desk.
_LAST_ACTIVITY_PREFIX = "session_activity:"


async def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _create_token(data: dict, expires_delta: timedelta, *, signing_key: str) -> str:
    payload = data.copy()
    expire = datetime.now(timezone.utc) + expires_delta
    payload.update({"exp": expire, "iat": datetime.now(timezone.utc)})
    return jwt.encode(payload, signing_key, algorithm=settings.jwt_algorithm)  # type: ignore[arg-type]


def _decode_token(token: str, *, signing_key: str) -> Optional[dict]:
    try:
        return jwt.decode(token, signing_key, algorithms=[settings.jwt_algorithm])  # type: ignore[arg-type]
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def create_token(data: dict, expires_delta: timedelta) -> str:
    """Create a legacy-purpose JWT without changing its signing key.

    WOPI and realtime collaboration tokens intentionally remain on the
    application key so an auth-key cutover does not interrupt active work.
    Authentication code must use :func:`create_auth_token` instead.
    """

    return _create_token(data, expires_delta, signing_key=settings.secret_key)


def decode_token(token: str) -> Optional[dict]:
    """Decode a legacy-purpose JWT; never use this for authentication."""

    return _decode_token(token, signing_key=settings.secret_key)


def create_auth_token(data: dict, expires_delta: timedelta) -> str:
    """Create an access, refresh, MFA, or WebAuthn authentication JWT."""

    return _create_token(
        data,
        expires_delta,
        signing_key=settings.effective_auth_signing_key,
    )


def decode_auth_token(token: str) -> Optional[dict]:
    """Decode an authentication JWT under the current auth key only."""

    return _decode_token(token, signing_key=settings.effective_auth_signing_key)


async def is_revoked(token: str) -> bool:
    """Return ``True`` if the token is in the revocation set.

    Fails closed: when Redis can't be reached we cannot prove the token
    is *not* revoked, so we treat it as revoked. The alternative
    (returning ``False`` on outage) leaves a revoked session valid for
    the full access-token TTL — a 30-minute window in which an admin
    "revoke session" click silently does nothing.
    """
    try:
        r = await get_redis()
        return await r.exists(f"{_REVOKED_PREFIX}{token_hash(token)}") > 0
    except RedisError:
        logger.warning(
            "Redis unavailable during revocation check; failing closed (treating token as revoked)"
        )
        return True


async def revoke_token(token: str, ttl_seconds: int) -> None:
    """Persist a token revocation. Raises ``RedisRevocationUnavailable``
    on Redis failure so the caller can return a 503 — the previous
    behaviour swallowed the error and lied to the user about being
    logged out.
    """
    try:
        r = await get_redis()
        await r.set(f"{_REVOKED_PREFIX}{token_hash(token)}", "1", ex=ttl_seconds)
    except RedisError as exc:
        logger.error("Redis unavailable; failed to persist token revocation")
        raise RedisRevocationUnavailable(
            "Token revocation store is unavailable; revocation was not persisted"
        ) from exc


async def revoke_all_sessions_for_user(user_id: str) -> int:
    """Invalidate every active and future-with-old-iat token for a user.

    Sets the user's ``min_iat`` watermark to now(). All tokens issued
    before this moment will fail validation; the next sign-in produces
    a new token whose ``iat`` is past the watermark and is accepted
    normally. TTL covers the longest possible refresh-token lifetime so
    the watermark survives at least as long as any token it could reject.

    Returns the watermark. A caller that signs the same person in again must
    first wait for it with ``wait_until_newer_than_revocation``.

    Raises ``RedisRevocationUnavailable`` on Redis failure so admin
    "revoke all sessions" UIs surface the failure instead of silently
    succeeding.
    """
    ttl = int(settings.refresh_token_expire_days * 86400) + 3600
    # +1 covers same-epoch-second tokens. JWT iat is integer seconds, so
    # a token created in the same second as the revocation has iat ==
    # now and would survive a strict ``token_iat < min_iat`` check. An
    # ordinary next sign-in is seconds away; a request that issues a
    # replacement session itself waits for the watermark to pass.
    watermark = int(datetime.now(timezone.utc).timestamp()) + 1
    try:
        r = await get_redis()
        await r.set(f"{_USER_REVOKED_AFTER_PREFIX}{user_id}", str(watermark), ex=ttl)
    except RedisError as exc:
        logger.error(
            "Redis unavailable; failed to persist per-user revocation for %s",
            user_id,
        )
        raise RedisRevocationUnavailable(
            f"Per-user revocation store is unavailable for user {user_id}; "
            "watermark was not persisted"
        ) from exc
    return watermark


async def wait_until_newer_than_revocation(watermark: int) -> None:
    """Wait, at most about a second, until a new token's ``iat`` reaches ``watermark``."""
    while (remaining := watermark - datetime.now(timezone.utc).timestamp()) > 0:
        await asyncio.sleep(remaining)


async def _get_user_min_iat(user_id: str) -> int:
    """Read the per-user ``min_iat`` watermark.

    Returns 0 (= no watermark, every token's iat passes) when no
    watermark is set. Returns ``now() + 1`` when Redis is unavailable
    — failing closed against same-second tokens. JWT ``iat`` is in
    integer seconds, so a token created in the same epoch-second as
    the outage has ``token_iat == now()``; the gate
    ``token_iat < min_iat`` would let it through if min_iat were just
    ``now()``. Mirroring the ``+1`` already used by
    ``revoke_all_sessions_for_user`` keeps the fail-closed boundary
    tight regardless of call order. (Today ``is_revoked`` runs first
    and short-circuits, but that protection is one refactor away
    from disappearing.)
    """
    try:
        r = await get_redis()
        value = await r.get(f"{_USER_REVOKED_AFTER_PREFIX}{user_id}")
        return int(value) if value else 0
    except RedisError:
        logger.warning(
            "Redis unavailable during min_iat lookup; failing closed (rejecting all tokens for %s)",
            user_id,
        )
        return int(datetime.now(timezone.utc).timestamp()) + 1


async def _stamp_activity(token: str, ttl_seconds: int) -> None:
    """Update the per-token last-activity timestamp. No-op when the
    idle-timeout feature is disabled (the gate never reads the key, so
    writing it would be wasted work).

    Genuinely fails open on Redis error: a missed stamp delays the
    idle clock at worst, and stamping happens on every authenticated
    request — raising would convert a Redis blip into a flood of 5xxs.
    """
    if settings.auth_idle_timeout_minutes <= 0:
        return
    now = int(datetime.now(timezone.utc).timestamp())
    try:
        r = await get_redis()
        await r.set(f"{_LAST_ACTIVITY_PREFIX}{token_hash(token)}", str(now), ex=ttl_seconds)
    except RedisError:
        # Debug, not warning, because this fires on every authenticated
        # request when idle-timeout is on — at warning it would drown
        # the log with one entry per request during a Redis outage.
        logger.debug("Redis unavailable; failed to stamp activity for token")


async def _is_idle_expired(token: str) -> bool:
    """Idle-timeout gate.

    Returns ``False`` (still valid) when the feature is off, or when
    no last-activity stamp exists yet (first request after sign-in).
    Returns ``True`` when an existing stamp is older than the
    configured timeout.

    Fails closed on Redis error — when we cannot read the stamp we
    cannot prove the session is still active, so we treat it as
    expired. This pairs with ``is_revoked``'s fail-closed behaviour:
    during a Redis outage every authenticated request is rejected
    with 401 (forcing the user to log in again on recovery), which is
    safer than silently disabling every session-control gate.
    """
    if settings.auth_idle_timeout_minutes <= 0:
        return False
    try:
        r = await get_redis()
        value = await r.get(f"{_LAST_ACTIVITY_PREFIX}{token_hash(token)}")
        if value is None:
            return False
        last = int(value)
        elapsed_minutes = (datetime.now(timezone.utc).timestamp() - last) / 60.0
        return elapsed_minutes >= settings.auth_idle_timeout_minutes
    except RedisError:
        logger.warning(
            "Redis unavailable during idle-timeout check; "
            "failing closed (treating token as expired)"
        )
        return True


def issue_token_pair(user: User) -> AuthToken:
    """Issue a new access + refresh token pair for a user."""
    access_expires = timedelta(minutes=settings.access_token_expire_minutes)
    refresh_expires = timedelta(days=settings.refresh_token_expire_days)

    access_data = {
        "sub": str(user.id),
        "email": user.email,
        "display_name": user.display_name,
        "is_admin": user.is_admin,
        "force_password_change": bool(user.force_password_change),
        # Tenant-id claim. Embedded so ``get_current_user``
        # can stamp the tenant contextvar without a per-request DB
        # round-trip. ``None`` for deployments without tenants enabled
        # where ``users.tenant_id`` is unset; consumers treat that as
        # the legacy single-scope mode.
        "tenant_id": str(user.tenant_id) if user.tenant_id else None,
        "type": "access",
    }
    access_token = create_auth_token(access_data, access_expires)

    # ``jti`` keeps every refresh token distinct. Without it, a pair issued
    # in the same epoch second as the one it rotates (``iat`` and ``exp``
    # are whole seconds) is byte-identical to its revoked parent, so the
    # fresh session is born revoked.
    refresh_data = {"sub": str(user.id), "type": "refresh", "jti": uuid.uuid4().hex}
    refresh_token = create_auth_token(refresh_data, refresh_expires)

    return AuthToken(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=int(access_expires.total_seconds()),
    )


_DEFAULT_IS_REVOKED = is_revoked
_DEFAULT_GET_USER_MIN_IAT = _get_user_min_iat
_DEFAULT_IS_IDLE_EXPIRED = _is_idle_expired


async def _validate_session_controls(token: str, user_id: str, token_iat: int) -> bool:
    """Verify revocation, user watermark, and idle timeout in one Redis MGET."""
    check_idle = settings.auth_idle_timeout_minutes > 0
    helpers_unpatched = (
        is_revoked is _DEFAULT_IS_REVOKED
        and _get_user_min_iat is _DEFAULT_GET_USER_MIN_IAT
        and _is_idle_expired is _DEFAULT_IS_IDLE_EXPIRED
    )
    if helpers_unpatched:
        try:
            r = await get_redis()
            mget = getattr(r, "mget", None)
            if callable(mget):
                digest = token_hash(token)
                keys = [
                    f"{_REVOKED_PREFIX}{digest}",
                    f"{_USER_REVOKED_AFTER_PREFIX}{user_id}",
                ]
                if check_idle:
                    keys.append(f"{_LAST_ACTIVITY_PREFIX}{digest}")
                values = await mget(keys)
                if values[0] is not None:
                    return False
                min_iat = int(values[1]) if values[1] else 0
                if min_iat and token_iat < min_iat:
                    return False
                if check_idle and values[2] is not None:
                    last = int(values[2])
                    elapsed_minutes = (datetime.now(timezone.utc).timestamp() - last) / 60.0
                    if elapsed_minutes >= settings.auth_idle_timeout_minutes:
                        return False
                return True
        except RedisError:
            logger.warning("Redis unavailable during access token validation; failing closed")
            return False
    if await is_revoked(token):
        return False
    min_iat = await _get_user_min_iat(user_id)
    if min_iat and token_iat < min_iat:
        return False
    return not await _is_idle_expired(token)


async def validate_access_token(token: str) -> Optional[AuthUser]:
    """Validate a JWT access token and return the AuthUser if valid.

    Layered checks:
      1. JWT signature + exp (pure CPU, no I/O).
      2. Single batched Redis ``MGET`` for per-token revocation, per-user
         ``min_iat`` watermark, and (if enabled) per-token idle timeout —
         falling back to individual helpers when a test overrides them or
         omits ``mget``. All Redis errors fail closed.
    Activity is stamped after every successful validation so the
    timeout starts from the most recent request, not from token issue.
    """
    payload = decode_auth_token(token)
    if payload is None or payload.get("type") != "access":
        return None

    try:
        user_id = payload["sub"]
        token_iat = int(payload.get("iat", 0))
        if not await _validate_session_controls(token, user_id, token_iat):
            return None
        # Update activity timestamp BEFORE returning so concurrent
        # requests don't race the idle-timeout window. TTL bounded by
        # remaining JWT lifetime so the key auto-expires with the token.
        exp = int(payload.get("exp", 0))
        remaining = max(exp - int(datetime.now(timezone.utc).timestamp()), 60)
        await _stamp_activity(token, remaining)
        # Tenant-id claim semantics:
        #   - key absent  → legacy token issued before the tenant-id
        #                   claim existed; treat as unscoped
        #   - value None  → user has no home tenant (single-scope mode)
        #   - value str   → must parse as a UUID; malformed REJECTS the
        #                   token rather than silently downgrading to
        #                   unscoped. A malformed claim post-signature-
        #                   validation means the issuer corrupted the
        #                   row; silently treating it as None would be
        #                   a privilege escalation once
        #                   ``apply_tenant_filter`` callers roll out
        #                   (the request would suddenly see every
        #                   tenant's rows).
        raw_tenant_id = payload.get("tenant_id")
        tenant_id: Optional[uuid.UUID] = None
        if raw_tenant_id is not None:
            try:
                tenant_id = uuid.UUID(str(raw_tenant_id))
            except ValueError:
                logger.warning(
                    "JWT payload has malformed tenant_id %r; rejecting token",
                    raw_tenant_id,
                )
                return None
        return AuthUser(
            user_id=user_id,
            email=payload["email"],
            display_name=payload["display_name"],
            is_admin=payload.get("is_admin", False),
            tenant_id=tenant_id,
            force_password_change=bool(payload.get("force_password_change", False)),
        )
    except KeyError:
        logger.warning("JWT payload missing required claims")
        return None


async def revoke(token: str) -> bool:
    """Revoke a token (access or refresh) by adding it to the Redis
    blocklist.

    Raises ``RedisRevocationUnavailable`` when the revocation cannot
    be persisted (Redis outage). Callers MUST catch this and surface a
    5xx-class response — silently swallowing it would leave the user
    believing their token was revoked while it remains valid for the
    rest of its TTL. The auth providers (``LocalAuthProvider``,
    ``OIDCAuthProvider``) delegate without catching, so the exception
    propagates up to the outermost caller; ``backend.api.auth.logout``
    already wraps with ``try/except RedisRevocationUnavailable`` and
    records the failure in the audit event. Any new caller must wrap
    similarly.
    """
    payload = decode_auth_token(token)
    if payload is not None and "exp" in payload:
        remaining = int(payload["exp"] - datetime.now(timezone.utc).timestamp())
        ttl = max(remaining, 60)
    else:
        ttl = int(settings.refresh_token_expire_days * 86400)
    await revoke_token(token, ttl)
    return True
