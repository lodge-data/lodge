"""Refresh rotation is idempotent inside the reuse grace window.

Two browser tabs share one cookie jar and their access tokens expire in the
same second, so both call ``/auth/refresh`` with the same refresh token at
once. Before the rotation record, the slower call got 401, its response
cleared the cookies the faster call had just set, and the person was signed
out of every tab mid-write.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager

import pytest

import backend.core.auth.tokens as tokens
from backend.models.access.sessions import AuthSession
from backend.models.access.users import User

pytestmark = pytest.mark.unit


class _Result:
    def __init__(self, user: User | None) -> None:
        self._user = user

    def first(self) -> User | None:
        return self._user


class _Session:
    def __init__(self, user: User | None, lookups: list[int]) -> None:
        self._user = user
        self._lookups = lookups

    def exec(self, statement) -> _Result:
        if statement.column_descriptions[0]["entity"] is AuthSession:
            return _Result(None)
        self._lookups.append(1)
        return _Result(self._user)


def _session_factory(user: User | None, lookups: list[int]):
    @contextmanager
    def factory():
        yield _Session(user, lookups)

    return factory


@pytest.fixture
def user() -> User:
    return User(
        id=uuid.uuid4(),
        email="alice@acme.com",
        display_name="Alice",
        is_admin=False,
        is_active=True,
    )


@pytest.fixture
def refresh_token(user: User) -> str:
    return tokens.issue_token_pair(user).refresh_token


@pytest.fixture
def factory(user: User):
    return _session_factory(user, [])


def _record_key(refresh_token: str) -> str:
    return f"refresh_rotation:{tokens.token_hash(refresh_token)}"


@pytest.mark.asyncio
async def test_concurrent_refreshes_share_one_successor(async_redis, user, refresh_token):
    lookups: list[int] = []
    factory = _session_factory(user, lookups)

    first, second = await asyncio.gather(
        tokens.refresh_token_pair(refresh_token, factory),
        tokens.refresh_token_pair(refresh_token, factory),
    )

    assert first is not None and second is not None
    assert first == second
    # Exactly one caller rotated; the other was handed the same pair.
    assert len(lookups) == 1
    assert await tokens.is_revoked(refresh_token)
    assert not await tokens.is_revoked(first.refresh_token)


@pytest.mark.asyncio
async def test_stale_tab_replay_inside_window_gets_same_successor(
    async_redis, refresh_token, factory
):
    rotated = await tokens.refresh_token_pair(refresh_token, factory)
    replayed = await tokens.refresh_token_pair(refresh_token, factory)

    assert rotated is not None
    assert replayed == rotated


@pytest.mark.asyncio
async def test_replay_after_window_is_refused(async_redis, refresh_token, factory):
    assert await tokens.refresh_token_pair(refresh_token, factory) is not None
    ttl = await async_redis.ttl(_record_key(refresh_token))
    assert 0 < ttl <= tokens.REFRESH_REUSE_GRACE_SECONDS

    await async_redis.delete(_record_key(refresh_token))

    assert await tokens.refresh_token_pair(refresh_token, factory) is None


@pytest.mark.asyncio
async def test_signed_out_successor_is_not_resurrected(async_redis, refresh_token, factory):
    successor = await tokens.refresh_token_pair(refresh_token, factory)
    assert successor is not None

    await tokens.revoke(successor.refresh_token)

    assert await tokens.refresh_token_pair(refresh_token, factory) is None


@pytest.mark.asyncio
async def test_revoke_all_ends_the_window(async_redis, user, refresh_token, factory):
    assert await tokens.refresh_token_pair(refresh_token, factory) is not None

    await tokens.revoke_all_sessions_for_user(str(user.id))

    assert await tokens.refresh_token_pair(refresh_token, factory) is None


@pytest.mark.asyncio
async def test_logged_out_token_refused_for_every_concurrent_caller(
    async_redis, user, refresh_token
):
    await tokens.revoke(refresh_token)
    lookups: list[int] = []
    factory = _session_factory(user, lookups)

    results = await asyncio.gather(
        tokens.refresh_token_pair(refresh_token, factory),
        tokens.refresh_token_pair(refresh_token, factory),
    )

    assert results == [None, None]
    assert lookups == []


@pytest.mark.asyncio
async def test_inactive_user_refused_for_every_concurrent_caller(async_redis, user, refresh_token):
    factory = _session_factory(None, [])

    results = await asyncio.gather(
        tokens.refresh_token_pair(refresh_token, factory),
        tokens.refresh_token_pair(refresh_token, factory),
    )

    assert results == [None, None]
    assert not await tokens.is_revoked(refresh_token)


@pytest.mark.asyncio
async def test_successor_record_is_sealed(async_redis, refresh_token, factory):
    """The record never holds a usable token in the clear, and a tampered one is refused."""
    successor = await tokens.refresh_token_pair(refresh_token, factory)
    assert successor is not None
    key = _record_key(refresh_token)
    record = await async_redis.get(key)

    assert successor.refresh_token not in record
    assert successor.access_token not in record

    await async_redis.set(key, record[:-4] + "AAAA", keepttl=True)
    assert await tokens.refresh_token_pair(refresh_token, factory) is None


@pytest.mark.asyncio
async def test_waiter_gives_up_when_rotation_never_settles(
    async_redis, refresh_token, factory, monkeypatch
):
    monkeypatch.setattr(tokens, "_SUCCESSOR_WAIT_SECONDS", 0.1)
    await async_redis.set(_record_key(refresh_token), "pending", ex=30)

    assert await tokens.refresh_token_pair(refresh_token, factory) is None
