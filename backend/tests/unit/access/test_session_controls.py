"""Tests for the per-user session revocation + idle-timeout gates
(part of the SSO scoping work). Exercises the Redis-backed paths in
``backend.core.auth.tokens`` against the shared ``async_redis`` fixture
in conftest."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

import backend.core.auth.tokens as tokens
from backend.config import settings

pytestmark = pytest.mark.unit


@pytest.fixture
def short_access_token():
    """An access-token JWT for a synthetic user with a fresh iat."""
    user_id = str(uuid.uuid4())
    token = tokens.create_token(
        {
            "sub": user_id,
            "email": "alice@acme.com",
            "display_name": "Alice",
            "is_admin": False,
            "type": "access",
        },
        timedelta(minutes=5),
    )
    return user_id, token


class TestRevokeAllSessionsForUser:
    @pytest.mark.asyncio
    async def test_token_passes_when_no_watermark(self, short_access_token, async_redis):
        _, token = short_access_token
        result = await tokens.validate_access_token(token)
        assert result is not None

    @pytest.mark.asyncio
    async def test_token_rejected_after_revoke_all(self, short_access_token, async_redis):
        user_id, token = short_access_token
        await tokens.revoke_all_sessions_for_user(user_id)
        result = await tokens.validate_access_token(token)
        assert result is None

    @pytest.mark.asyncio
    async def test_token_issued_after_watermark_passes(self, short_access_token, async_redis):
        # Revoke first; new tokens issued AFTER the watermark have a
        # newer iat and must validate normally.
        user_id, _ = short_access_token
        await tokens.revoke_all_sessions_for_user(user_id)
        # Sleep beyond the watermark's 1-second resolution. Without
        # this, a token created in the same second as the watermark
        # could land on iat == min_iat (passes) OR iat < min_iat
        # (rejected) depending on rounding.
        import asyncio

        await asyncio.sleep(1.1)
        new_token = tokens.create_token(
            {
                "sub": user_id,
                "email": "alice@acme.com",
                "display_name": "Alice",
                "is_admin": False,
                "type": "access",
            },
            timedelta(minutes=5),
        )
        result = await tokens.validate_access_token(new_token)
        assert result is not None


class TestIdleTimeout:
    @pytest.mark.asyncio
    async def test_disabled_does_not_reject(self, short_access_token, async_redis):
        original = settings.auth_idle_timeout_minutes
        settings.auth_idle_timeout_minutes = 0
        try:
            _, token = short_access_token
            assert await tokens._is_idle_expired(token) is False
            assert await tokens.validate_access_token(token) is not None
        finally:
            settings.auth_idle_timeout_minutes = original

    @pytest.mark.asyncio
    async def test_first_request_is_not_idle(self, short_access_token, async_redis):
        # No prior activity stamp = first request after sign-in. Must
        # pass; the gate only fires on subsequent requests after the
        # stamp has aged out.
        original = settings.auth_idle_timeout_minutes
        settings.auth_idle_timeout_minutes = 30
        try:
            _, token = short_access_token
            assert await tokens._is_idle_expired(token) is False
        finally:
            settings.auth_idle_timeout_minutes = original

    @pytest.mark.asyncio
    async def test_aged_stamp_triggers_rejection(self, short_access_token, async_redis):
        # Manually plant an old activity stamp; the gate must reject.
        original = settings.auth_idle_timeout_minutes
        settings.auth_idle_timeout_minutes = 10
        try:
            _, token = short_access_token
            stale = "0"  # epoch 0 = always older than 10 minutes ago
            await async_redis.set(
                f"{tokens._LAST_ACTIVITY_PREFIX}{tokens.token_hash(token)}",
                stale,
            )
            assert await tokens._is_idle_expired(token) is True
            # Full validate path must also reject.
            assert await tokens.validate_access_token(token) is None
        finally:
            settings.auth_idle_timeout_minutes = original

    @pytest.mark.asyncio
    async def test_validate_stamps_activity(self, short_access_token, async_redis):
        # When idle-timeout is enabled, a successful validate must
        # leave a fresh activity stamp so subsequent requests slide the
        # window forward.
        original = settings.auth_idle_timeout_minutes
        settings.auth_idle_timeout_minutes = 30
        try:
            _, token = short_access_token
            await tokens.validate_access_token(token)
            stamp = await async_redis.get(
                f"{tokens._LAST_ACTIVITY_PREFIX}{tokens.token_hash(token)}"
            )
            assert stamp is not None
        finally:
            settings.auth_idle_timeout_minutes = original


# ---------------------------------------------------------------------------
# Fail-closed behaviour during a Redis outage.
#
# The unhardened versions of ``is_revoked``, ``_get_user_min_iat``, and
# ``_is_idle_expired`` caught every exception and returned the value
# that allowed the token through. That meant: for the full TTL of any
# active access token (typically 30 minutes), Redis being unreachable
# silently disabled three security gates simultaneously — admin
# "revoke session" actions stopped revoking, the bulk-revocation
# watermark stopped being read, and the idle-timeout stopped firing.
#
# Each test here patches ``get_redis`` to return a client whose
# operations raise ``ConnectionError``, then asserts the gate fails
# closed (rejects the token) instead of failing open.
# ---------------------------------------------------------------------------


class _BrokenRedis:
    """Stub Redis client whose every operation raises ``ConnectionError``.

    Mirrors the real ``redis.exceptions.ConnectionError`` shape so the
    ``except RedisError`` in the production code matches without
    pulling in a full mock framework.
    """

    @staticmethod
    async def exists(*_args, **_kwargs):
        from redis.exceptions import ConnectionError as RedisConnError

        raise RedisConnError("simulated outage")

    @staticmethod
    async def get(*_args, **_kwargs):
        from redis.exceptions import ConnectionError as RedisConnError

        raise RedisConnError("simulated outage")

    @staticmethod
    async def set(*_args, **_kwargs):
        from redis.exceptions import ConnectionError as RedisConnError

        raise RedisConnError("simulated outage")


@pytest.fixture
def broken_redis(monkeypatch):
    """Patch ``get_redis`` so every Redis call raises ConnectionError."""
    import backend.core.auth.tokens as _tokens

    async def _get_broken_redis():
        return _BrokenRedis()

    monkeypatch.setattr(_tokens, "get_redis", _get_broken_redis)
    return _BrokenRedis()


class TestRedisOutageFailsClosed:
    @pytest.mark.asyncio
    async def test_is_revoked_fails_closed(self, short_access_token, broken_redis):
        _, token = short_access_token
        # Cannot prove the token is *not* revoked → must report revoked.
        assert await tokens.is_revoked(token) is True

    @pytest.mark.asyncio
    async def test_get_user_min_iat_fails_closed(self, short_access_token, broken_redis):
        user_id, _ = short_access_token
        # Returns ``now()`` so any live token's iat (which is at least
        # one whole second in the past) is older than the watermark.
        from datetime import datetime, timezone

        before = int(datetime.now(timezone.utc).timestamp())
        watermark = await tokens._get_user_min_iat(user_id)
        after = int(datetime.now(timezone.utc).timestamp())
        assert before <= watermark <= after + 1

    @pytest.mark.asyncio
    async def test_is_idle_expired_fails_closed_when_enabled(
        self, short_access_token, broken_redis
    ):
        original = settings.auth_idle_timeout_minutes
        settings.auth_idle_timeout_minutes = 30
        try:
            _, token = short_access_token
            assert await tokens._is_idle_expired(token) is True
        finally:
            settings.auth_idle_timeout_minutes = original

    @pytest.mark.asyncio
    async def test_is_idle_expired_still_off_when_feature_disabled(
        self, short_access_token, broken_redis
    ):
        # Feature gate short-circuits BEFORE any Redis call, so a Redis
        # outage with idle-timeout disabled doesn't manufacture a
        # spurious "expired" verdict.
        original = settings.auth_idle_timeout_minutes
        settings.auth_idle_timeout_minutes = 0
        try:
            _, token = short_access_token
            assert await tokens._is_idle_expired(token) is False
        finally:
            settings.auth_idle_timeout_minutes = original

    @pytest.mark.asyncio
    async def test_validate_access_token_rejects_during_outage(
        self, short_access_token, broken_redis
    ):
        # End-to-end: ``is_revoked`` fails closed first, so the
        # validate path returns None without even decoding the JWT.
        _, token = short_access_token
        assert await tokens.validate_access_token(token) is None

    @pytest.mark.asyncio
    async def test_revoke_token_raises_on_outage(self, broken_redis):
        with pytest.raises(tokens.RedisRevocationUnavailable):
            await tokens.revoke_token("any-token", ttl_seconds=60)

    @pytest.mark.asyncio
    async def test_revoke_all_sessions_raises_on_outage(self, broken_redis):
        with pytest.raises(tokens.RedisRevocationUnavailable):
            await tokens.revoke_all_sessions_for_user(str(uuid.uuid4()))

    @pytest.mark.asyncio
    async def test_refresh_returns_none_on_outage(self, broken_redis, db_session):
        # A refresh attempt during a Redis outage must not produce a
        # new token pair — issuing one without revoking the old refresh
        # leaves two valid refresh tokens for the same session.
        from backend.models.access.users import User

        user = User(email="bob@acme.com", display_name="Bob", is_active=True)
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)

        refresh = tokens.create_token(
            {"sub": str(user.id), "type": "refresh"},
            timedelta(days=7),
        )

        def _factory():
            from contextlib import contextmanager

            @contextmanager
            def _scope():
                yield db_session

            return _scope()

        result = await tokens.refresh_token_pair(refresh, _factory)
        assert result is None


class TestTenantClaim:
    """tenant_id JWT claim handling.

    Three states:

    * key absent — pre-tenant-scoping token, treat as unscoped (None on AuthUser)
    * value None — user has no home tenant; valid token, AuthUser.tenant_id=None
    * value str  — must parse as a UUID; malformed REJECTS the token
    """

    @pytest.mark.asyncio
    async def test_legacy_token_without_claim_validates_as_unscoped(self, async_redis):
        # Legacy token shape (no tenant_id key at all).
        token = tokens.create_token(
            {
                "sub": str(uuid.uuid4()),
                "email": "legacy@acme.com",
                "display_name": "Legacy",
                "is_admin": False,
                "type": "access",
            },
            timedelta(minutes=5),
        )
        result = await tokens.validate_access_token(token)
        assert result is not None
        assert result.tenant_id is None

    @pytest.mark.asyncio
    async def test_explicit_null_claim_validates_as_unscoped(self, async_redis):
        # User without a home tenant: claim is present but null.
        token = tokens.create_token(
            {
                "sub": str(uuid.uuid4()),
                "email": "unscoped@acme.com",
                "display_name": "Unscoped",
                "is_admin": False,
                "tenant_id": None,
                "type": "access",
            },
            timedelta(minutes=5),
        )
        result = await tokens.validate_access_token(token)
        assert result is not None
        assert result.tenant_id is None

    @pytest.mark.asyncio
    async def test_uuid_claim_round_trips_to_auth_user(self, async_redis):
        tenant = uuid.uuid4()
        token = tokens.create_token(
            {
                "sub": str(uuid.uuid4()),
                "email": "scoped@acme.com",
                "display_name": "Scoped",
                "is_admin": False,
                "tenant_id": str(tenant),
                "type": "access",
            },
            timedelta(minutes=5),
        )
        result = await tokens.validate_access_token(token)
        assert result is not None
        assert result.tenant_id == tenant

    @pytest.mark.asyncio
    async def test_malformed_tenant_id_rejects_token(self, async_redis):
        # A non-UUID string in the claim must reject the whole token,
        # not silently downgrade to unscoped — that would be a privilege
        # escalation once apply_tenant_filter callers roll out.
        token = tokens.create_token(
            {
                "sub": str(uuid.uuid4()),
                "email": "corrupt@acme.com",
                "display_name": "Corrupt",
                "is_admin": False,
                "tenant_id": "not-a-uuid",
                "type": "access",
            },
            timedelta(minutes=5),
        )
        result = await tokens.validate_access_token(token)
        assert result is None


class TestBatchedSessionValidation:
    @pytest.mark.asyncio
    async def test_validate_access_token_batches_checks_in_one_mget(
        self, short_access_token, monkeypatch
    ):
        _, token = short_access_token
        mget_calls: list[list[str]] = []

        class _CountingRedis:
            async def mget(self, keys: list[str]):
                mget_calls.append(list(keys))
                return [None for _ in keys]

            async def set(self, *args, **kwargs):
                return True

        async def _get_redis():
            return _CountingRedis()

        monkeypatch.setattr(tokens, "get_redis", _get_redis)
        monkeypatch.setattr(tokens.settings, "auth_idle_timeout_minutes", 0)
        user = await tokens.validate_access_token(token)
        assert user is not None
        assert len(mget_calls) == 1
        assert len(mget_calls[0]) == 2

        monkeypatch.setattr(tokens.settings, "auth_idle_timeout_minutes", 30)
        user = await tokens.validate_access_token(token)
        assert user is not None
        assert len(mget_calls) == 2
        assert len(mget_calls[1]) == 3

    @pytest.mark.asyncio
    async def test_validate_access_token_mget_fails_closed_on_redis_error(
        self, short_access_token, monkeypatch
    ):
        from redis.exceptions import ConnectionError as RedisConnectionError

        _, token = short_access_token

        class _FailingMgetRedis:
            async def mget(self, keys: list[str]):
                raise RedisConnectionError("redis down")

        async def _get_redis():
            return _FailingMgetRedis()

        monkeypatch.setattr(tokens, "get_redis", _get_redis)
        assert await tokens.validate_access_token(token) is None
