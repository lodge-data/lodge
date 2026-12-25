"""Redis-backed lock store for the WOPI Lock / Unlock / RefreshLock cycle.

WOPI says: when a client (Collabora) opens a doc for editing it issues
``X-WOPI-Override: LOCK`` with an opaque ``X-WOPI-Lock: <token>``
header. The host MUST refuse subsequent PutFile calls whose lock token
doesn't match. RefreshLock bumps the TTL; Unlock releases. The lock is
the host's optimistic-concurrency lever for "two editors think they
own the same file."

Lodge's existing per-token-revocation Redis usage is the right
substrate: low-latency reads on every WOPI request, automatic TTL
expiry if a Collabora kit crashes without unlocking, and no Postgres
write amplification on the editor hot path.

Lock TTL is 30 minutes — the WOPI spec's recommended floor. Collabora
refreshes well inside that window (typically every few minutes). A
real crash that leaves a stale lock self-clears in 30 min.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

import redis.asyncio as aioredis
from redis.exceptions import RedisError

# Import the module (not the symbol) so the conftest's
# ``async_redis`` fixture, which monkeypatches
# ``backend.core.auth.tokens.get_redis``, actually takes effect on
# the path we call. ``from backend.core.auth.tokens import get_redis``
# would capture the original function reference at import time and
# bypass the patch.
import backend.core.auth.tokens as _auth_tokens
from backend.core.project_branches.namespace import current_project_branch_namespace

logger = logging.getLogger(__name__)

# Redis key prefix; keep distinct from the auth-token revocation store
# (``revoked:``) so a future ``KEYS wopi:lock:*`` admin operation
# never collides with auth-state cleanup.
_LOCK_KEY_PREFIX = "wopi:lock:"

# WOPI spec recommends 30 min. Collabora refreshes well inside this
# window during normal operation; the floor exists to recover from a
# crashed kit that never sent UNLOCK.
DEFAULT_LOCK_TTL_SECONDS = 30 * 60


class LockConflict(RuntimeError):
    """Raised by :func:`acquire_lock` when a different lock is already
    held on the file. WOPI translates this into a 409 with the current
    lock token in the ``X-WOPI-Lock`` response header so the caller
    sees who's holding it."""

    def __init__(self, current_token: str) -> None:
        super().__init__(f"file already locked by different token: {current_token!r}")
        self.current_token = current_token


@dataclass(frozen=True)
class WopiLock:
    """A live lock on a workspace's blob. ``expires_at`` is set by Redis
    and is the deadline after which the lock self-clears."""

    file_id: str
    token: str
    expires_at: datetime


def _key(file_id: str) -> str:
    return f"{_LOCK_KEY_PREFIX}{current_project_branch_namespace()}:{file_id}"


async def _redis() -> aioredis.Redis:
    return await _auth_tokens.get_redis()


async def acquire_lock(
    *,
    file_id: str,
    lock_token: str,
    ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
) -> WopiLock:
    """Try to claim the lock for ``file_id`` with ``lock_token``.

    If no lock exists, claims it. If our same token already holds the
    lock, refreshes the TTL (idempotent — Collabora occasionally
    re-sends LOCK on reconnect). If a *different* token holds the lock,
    raises :class:`LockConflict` so the route can return 409 with the
    current lock in ``X-WOPI-Lock``.
    """
    r = await _redis()
    key = _key(file_id)
    try:
        # SET NX EX = atomic "claim if not held". Returns True on
        # success, None when the key already exists.
        if await r.set(key, lock_token, ex=ttl_seconds, nx=True):
            return WopiLock(
                file_id=file_id,
                token=lock_token,
                expires_at=_deadline(ttl_seconds),
            )
        # Already locked. Read what's there. If it's our same token,
        # treat as a refresh (idempotent re-LOCK). If different, raise.
        current = await r.get(key)
        if current == lock_token:
            await r.expire(key, ttl_seconds)
            return WopiLock(
                file_id=file_id,
                token=lock_token,
                expires_at=_deadline(ttl_seconds),
            )
        raise LockConflict(current_token=current or "")
    except RedisError as exc:
        logger.error("redis unavailable acquiring WOPI lock for %s", file_id, exc_info=True)
        raise RuntimeError("WOPI lock store unavailable") from exc


async def refresh_lock(
    *,
    file_id: str,
    lock_token: str,
    ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
) -> WopiLock:
    """Bump the TTL on an existing lock. Raises :class:`LockConflict`
    if the held token differs (caller returns 409); raises
    :class:`LockConflict` with an empty current token if no lock is
    held at all (caller returns 409 with empty ``X-WOPI-Lock``)."""
    r = await _redis()
    key = _key(file_id)
    try:
        current = await r.get(key)
        if current is None:
            raise LockConflict(current_token="")
        if current != lock_token:
            raise LockConflict(current_token=current)
        await r.expire(key, ttl_seconds)
        return WopiLock(
            file_id=file_id,
            token=lock_token,
            expires_at=_deadline(ttl_seconds),
        )
    except RedisError as exc:
        logger.error("redis unavailable refreshing WOPI lock for %s", file_id, exc_info=True)
        raise RuntimeError("WOPI lock store unavailable") from exc


async def release_lock(*, file_id: str, lock_token: str) -> None:
    """Drop the lock. Idempotent on missing keys. Raises
    :class:`LockConflict` only if a *different* token holds the lock —
    a wrong-token UNLOCK should NOT silently drop someone else's lock."""
    r = await _redis()
    key = _key(file_id)
    try:
        current = await r.get(key)
        if current is None:
            return
        if current != lock_token:
            raise LockConflict(current_token=current)
        await r.delete(key)
    except RedisError as exc:
        logger.error("redis unavailable releasing WOPI lock for %s", file_id, exc_info=True)
        raise RuntimeError("WOPI lock store unavailable") from exc


async def get_lock(*, file_id: str) -> WopiLock | None:
    """Return the currently-held lock, or ``None`` if unlocked. Used
    by GET_LOCK and by the agent tool to decide whether to attempt a
    surgical write."""
    r = await _redis()
    key = _key(file_id)
    try:
        token = await r.get(key)
        if token is None:
            return None
        ttl = await r.ttl(key)
        # ttl == -1 means "no expiry" (we always set one, so this is a
        # data anomaly); ttl == -2 means "key vanished between get and
        # ttl" — treat both as "lock is gone" by reading again.
        if ttl < 0:
            return None
        return WopiLock(file_id=file_id, token=token, expires_at=_deadline(ttl))
    except RedisError as exc:
        logger.error("redis unavailable reading WOPI lock for %s", file_id, exc_info=True)
        raise RuntimeError("WOPI lock store unavailable") from exc


def get_lock_sync(*, file_id: str) -> WopiLock | None:
    """Synchronous variant of :func:`get_lock` for callers that run
    outside an event loop.

    The agent's ``DocumentWorkspaceControlTool`` runs synchronously
    inside ``Tool.execute``'s thread; calling ``asyncio.run`` from
    inside FastAPI's running loop would crash. This path reads the
    same Redis keyspace (``wopi:lock:*``) via Lodge's sync redis
    client so agent + WOPI host see one coherent lock store.
    """
    from backend.core.clients.redis import get_redis as _get_redis_sync

    r = _get_redis_sync()
    key = _key(file_id)
    try:
        raw = r.get(key)
        if raw is None:
            return None
        # The sync redis client doesn't set decode_responses=True
        # globally — values come back as bytes on most call sites.
        token = raw.decode() if isinstance(raw, bytes) else str(raw)
        # redis-py's stubs union the sync + async returns; cast through
        # an explicit type check so mypy is happy and we still bail
        # cleanly on unexpected return shapes.
        ttl_raw = r.ttl(key)
        if not isinstance(ttl_raw, (int, float)):
            return None
        ttl = int(ttl_raw)
        if ttl < 0:
            return None
        return WopiLock(file_id=file_id, token=token, expires_at=_deadline(ttl))
    except RedisError as exc:
        logger.error("redis unavailable reading WOPI lock (sync) for %s", file_id, exc_info=True)
        raise RuntimeError("WOPI lock store unavailable") from exc


def _deadline(ttl_seconds: int) -> datetime:
    from datetime import timedelta as _td

    return datetime.now(timezone.utc) + _td(seconds=ttl_seconds)
