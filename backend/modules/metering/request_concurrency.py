"""In-flight request ceilings without a database lock.

A tenant's ``max_concurrent_requests`` used to be enforced by a tenant-wide
advisory lock plus a hot balance row, so every request of that tenant queued
behind every other. The ceiling is now one Redis sorted set per scope whose
members are leases, one per in-flight request, scored by expiry time:

* acquire is a single atomic script: drop expired leases, refuse when the set
  already holds ``limit`` leases, otherwise add this request's lease;
* release removes the lease;
* a process that is alive renews its leases every ``RENEW_INTERVAL_S``, so a
  response stream that outlives ``LEASE_TTL_S`` keeps its slot;
* a process that dies stops renewing, and its leases expire within
  ``LEASE_TTL_S``, so a crash cannot leak slots.

Keyspace: one key per scope that has a ceiling, at most ``limit`` members, each
key expiring on its own. Redis time (``TIME``) stamps every lease, so replicas
with different clocks agree.

When Redis cannot answer (error or timeout, both bounded by ``SOCKET_TIMEOUT_S``)
admission does not fail: the circuit opens for ``RETRY_AFTER_FAILURE_S`` and
requests are counted by this process alone. The ceiling then holds per process
instead of per deployment (at most replicas x ceiling in flight), which keeps
the API serving through a Redis blip instead of refusing every request. Slots
taken before the blip expire on their own.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from backend.config import settings
from backend.modules.metering.admission import AdmissionRefused

logger = logging.getLogger(__name__)

LEASE_TTL_S = 90
RENEW_INTERVAL_S = 30
SOCKET_TIMEOUT_S = 0.5
RETRY_AFTER_FAILURE_S = 5.0
_KEY_PREFIX = "lodge:admit:req:"

_ACQUIRE = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('ZADD', KEYS[1], now + tonumber(ARGV[1]), ARGV[3])
redis.call('PEXPIRE', KEYS[1], ARGV[1])
return 1
"""

# XX renews only leases that still exist; a lease the sweep already dropped
# stays dropped rather than being resurrected past the ceiling.
_RENEW = """
local t = redis.call('TIME')
local until_ms = t[1] * 1000 + math.floor(t[2] / 1000) + tonumber(ARGV[1])
for i = 2, #ARGV do redis.call('ZADD', KEYS[1], 'XX', until_ms, ARGV[i]) end
redis.call('PEXPIRE', KEYS[1], ARGV[1])
return 1
"""


@dataclass(eq=False)
class Lease:
    scope: str
    token: str
    remote: bool


class ConcurrencyLeases:
    def __init__(self, ttl_s: int = LEASE_TTL_S) -> None:
        self.ttl_s = ttl_s
        self._local: dict[str, int] = {}
        self._held: dict[str, Lease] = {}
        self._down_until = 0.0
        self._connection: tuple[asyncio.AbstractEventLoop, aioredis.Redis, Any, Any] | None = None

    def _redis(self) -> tuple[aioredis.Redis, Any, Any]:
        """The client and its two scripts for the running loop (a client is loop-bound)."""
        loop = asyncio.get_running_loop()
        if self._connection is None or self._connection[0] is not loop:
            client = aioredis.from_url(
                settings.redis_url,
                socket_timeout=SOCKET_TIMEOUT_S,
                socket_connect_timeout=SOCKET_TIMEOUT_S,
            )
            self._connection = (
                loop,
                client,
                client.register_script(_ACQUIRE),
                client.register_script(_RENEW),
            )
        return self._connection[1:]

    def _trip(self, exc: BaseException) -> None:
        if time.monotonic() >= self._down_until:
            logger.warning(
                "Request concurrency store unavailable (%s); counting in this process for %ss",
                type(exc).__name__,
                RETRY_AFTER_FAILURE_S,
            )
        self._down_until = time.monotonic() + RETRY_AFTER_FAILURE_S

    @property
    def available(self) -> bool:
        return time.monotonic() >= self._down_until

    async def acquire(self, scope: str, limit: int) -> Lease:
        """Take one slot of ``scope`` or raise ``AdmissionRefused``."""
        token = uuid.uuid4().hex
        remote = False
        if self.available:
            try:
                _client, acquire, _renew = self._redis()
                granted = await acquire(
                    keys=[_KEY_PREFIX + scope], args=[self.ttl_s * 1000, limit, token]
                )
            except (RedisError, OSError, asyncio.TimeoutError) as exc:
                self._trip(exc)
            else:
                if not granted:
                    raise AdmissionRefused("api_calls", "concurrency_exhausted")
                remote = True
        if not remote and self._local.get(scope, 0) >= limit:
            raise AdmissionRefused("api_calls", "concurrency_exhausted")
        self._local[scope] = self._local.get(scope, 0) + 1
        lease = Lease(scope, token, remote)
        self._held[token] = lease
        return lease

    async def release(self, lease: Lease) -> None:
        if self._held.pop(lease.token, None) is None:
            return
        self._local[lease.scope] = max(0, self._local.get(lease.scope, 1) - 1)
        if not lease.remote or not self.available:
            return
        try:
            await self._redis()[0].zrem(_KEY_PREFIX + lease.scope, lease.token)
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            # The lease expires on its own; nothing else to undo.
            self._trip(exc)

    async def renew(self) -> None:
        """Extend every lease this process still holds."""
        if not self.available:
            return
        by_scope: dict[str, list[str]] = {}
        for lease in list(self._held.values()):
            if lease.remote:
                by_scope.setdefault(lease.scope, []).append(lease.token)
        for scope, tokens in by_scope.items():
            try:
                _client, _acquire, renew = self._redis()
                await renew(keys=[_KEY_PREFIX + scope], args=[self.ttl_s * 1000, *tokens])
            except (RedisError, OSError, asyncio.TimeoutError) as exc:
                self._trip(exc)
                return
