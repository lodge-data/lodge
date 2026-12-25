"""Fail-closed concurrency admission for isolated readers."""

from __future__ import annotations

import asyncio
import socket
import threading
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import redis.asyncio as redis
from redis.exceptions import RedisError

from backend.config import settings

_LOCAL_LIMIT = 1
_GLOBAL_LIMIT = 4
_TENANT_LIMIT = 4
_TENANT_SAFETY_LIMIT = 4
_PROJECT_LIMIT = 2
_REPLICA_LIMIT = 1
_SOCKET_TIMEOUT = 1.0
_CLEANUP_MARGIN_SECONDS = 30
_guard = threading.Lock()
_local_in_flight = 0

_ACQUIRE = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
for i = 1, #KEYS do
  redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now)
  if redis.call('ZCARD', KEYS[i]) >= tonumber(ARGV[i + 2]) then return 0 end
end
for i = 1, #KEYS do
  redis.call('ZADD', KEYS[i], now + tonumber(ARGV[2]), ARGV[1])
  redis.call('PEXPIRE', KEYS[i], ARGV[2])
end
return 1
"""


class ReaderBusy(RuntimeError):
    """The reader could not reserve bounded execution capacity."""


@dataclass(frozen=True)
class ReaderLease:
    token: str
    keys: tuple[str, ...]
    ttl_ms: int
    redis_url: str


@asynccontextmanager
async def reader_slot(
    tenant: uuid.UUID | None, project: uuid.UUID, *, watchdog_seconds: int
) -> AsyncIterator[ReaderLease]:
    """Reserve global, tenant, and project slots before starting a child.

    The watchdog must kill the complete child process group within its stated
    deadline, including when the caller's event loop stops making progress.
    Slots expire only after that deadline; they are never allowed to fail open.
    """
    global _local_in_flight
    if watchdog_seconds <= 0:
        raise ValueError("watchdog_seconds must be positive")
    try:
        replica = socket.gethostname()
    except OSError as exc:
        raise ReaderBusy("Reader admission is unavailable. Try again shortly.") from exc
    if not replica:
        raise ReaderBusy("Reader admission is unavailable. Try again shortly.")
    token = uuid.uuid4().hex
    # Keep the existing key during rolling deploys so old and new readers share limits.
    prefix = "lodge:spreadsheet-reader:{admission}"
    keys = [
        f"{prefix}:global",
        f"{prefix}:tenant-safety",
        f"{prefix}:tenant:{tenant}",
        f"{prefix}:project:{project}",
        f"{prefix}:replica:{replica}",
    ]
    with _guard:
        if _local_in_flight >= _LOCAL_LIMIT:
            raise ReaderBusy("Readers are busy. Try again shortly.")
        _local_in_flight += 1
    client = None
    acquired = False
    try:
        try:
            client = redis.from_url(
                settings.redis_url,
                socket_timeout=_SOCKET_TIMEOUT,
                socket_connect_timeout=_SOCKET_TIMEOUT,
            )
            acquired = bool(
                await client.eval(
                    _ACQUIRE,
                    len(keys),
                    *keys,
                    token,
                    (watchdog_seconds + _CLEANUP_MARGIN_SECONDS) * 1000,
                    _GLOBAL_LIMIT,
                    _TENANT_SAFETY_LIMIT,
                    _TENANT_LIMIT,
                    _PROJECT_LIMIT,
                    _REPLICA_LIMIT,
                )
            )
        except (RedisError, OSError, asyncio.TimeoutError, ValueError) as exc:
            raise ReaderBusy("Reader admission is unavailable. Try again shortly.") from exc
        if not acquired:
            raise ReaderBusy("Readers are busy. Try again shortly.")
        yield ReaderLease(
            token,
            tuple(keys),
            (watchdog_seconds + _CLEANUP_MARGIN_SECONDS) * 1000,
            settings.redis_url,
        )
    finally:
        try:
            if acquired and client is not None:
                try:
                    await asyncio.shield(
                        client.eval(
                            "for i = 1, #KEYS do redis.call('ZREM', KEYS[i], ARGV[1]) end",
                            len(keys),
                            *keys,
                            token,
                        )
                    )
                except (RedisError, OSError, asyncio.TimeoutError):
                    # The watchdog stops the child before the leases expire.
                    pass
            if client is not None:
                await client.aclose()
        finally:
            with _guard:
                _local_in_flight -= 1
