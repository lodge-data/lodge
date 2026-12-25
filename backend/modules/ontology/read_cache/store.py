"""Encoded responses in Redis, bounded so the cache can never fill the instance.

An entry holds the exact bytes a read returned, gzip-compressed, and the data
version (``fence``) they were computed at. It lives under the request's identity
(project, tenant, branch, caller class, normalized request), not under its
version: a read is served only when the entry's fence equals the project's
current one, and the next miss overwrites it. At most one entry per identity can
exist, so stale versions never accumulate.

Beside each entry sits its *spec*: the normalized request that produced it, with
no principal and no identity data, so a worker can recompute the entry after the
data changes (``refresh.py``). The two are written, charged and evicted together.

Redis is shared with the job broker and runs without eviction: a full instance
fails every write on the platform. So every key carries a TTL, a running byte
counter charges each entry against a global budget, and the budget is enforced by
the cache itself: a write that would pass it first evicts the least recently hit
entries (a sorted set scored by last hit, renewed by ``touch`` at most once per
``read_cache_touch_seconds`` per entry and process). The TTL is not a correctness
mechanism, since an entry is served only at its current data version; it only
reclaims entries nobody asks for, so it is long. A write over the per-entry cap is
skipped. Reads use a bounded socket timeout and a circuit breaker: after a Redis
failure the cache is bypassed for a few seconds. Concurrent reads of the same
entry and version share their in-flight fetch. Every Redis failure, out-of-memory included, is a
miss; the cache never decides whether a request succeeds.
"""

from __future__ import annotations

import gzip
import json
import logging
import struct
import threading
import time
import zlib
from collections.abc import Sequence
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from typing import Any, cast

import redis

from backend.config import settings

logger = logging.getLogger(__name__)

_PREFIX = "lodge:rcache:v1"
_USED_KEY = f"{_PREFIX}:used"
_SIZES_KEY = f"{_PREFIX}:sizes"
_LRU_KEY = f"{_PREFIX}:lru"
_MAGIC = b"LRC2"
#: Counter row an entry costs beyond its bytes.
_KEY_OVERHEAD_BYTES = 256
_BREAKER_SECONDS = 5.0
_SCAN_BATCH = 500
#: Entries one write may evict, in batches of ``_EVICT_BATCH``.
_MAX_EVICTIONS = 256
_EVICT_BATCH = 8
#: Most distinct entries whose last touch a process remembers.
_MAX_TOUCH_MEMORY = 8_192
_FAILURE_BACKOFF_SECONDS = 600
_breaker_open_until = 0.0
_read_client: redis.Redis | None = None
_write_client: redis.Redis | None = None
_touched: dict[str, float] = {}
_read_lock = threading.Lock()
_inflight_reads: dict[tuple[str, str], Future[CachedResponse | None]] = {}
_READ_WAIT_SECONDS = 2.0


def _connect(connect_timeout: float, socket_timeout: float) -> redis.Redis:
    return redis.Redis.from_url(
        settings.redis_url,
        decode_responses=False,
        socket_connect_timeout=connect_timeout,
        socket_timeout=socket_timeout,
    )


def read_client() -> redis.Redis:
    """A bounded read client that can transfer a large entry under load."""

    global _read_client
    if _read_client is None:
        with _read_lock:
            if _read_client is None:
                _read_client = _connect(0.05, 0.75)
    return _read_client


def write_client() -> redis.Redis:
    """The client of the after-response store and of maintenance."""

    global _write_client
    if _write_client is None:
        _write_client = _connect(0.2, 2.0)
    return _write_client


def _tripped() -> bool:
    return time.monotonic() < _breaker_open_until


def _trip() -> None:
    global _breaker_open_until
    _breaker_open_until = time.monotonic() + _BREAKER_SECONDS


def _entry_key(identity: str) -> str:
    return f"{_PREFIX}:e:{identity}"


def _spec_key(identity: str) -> str:
    return f"{_PREFIX}:s:{identity}"


def _failure_key(identity: str) -> str:
    return f"{_PREFIX}:f:{identity}"


def _lease_key(scope: str) -> str:
    return f"{_PREFIX}:l:{scope}"


def compress(body: bytes) -> bytes:
    """Deterministic gzip, so a stored entry can be served with ``Content-Encoding: gzip``."""

    return gzip.compress(body, compresslevel=3, mtime=0)


@dataclass(frozen=True)
class CachedResponse:
    etag: str
    details: dict[str, Any]
    #: The response body, gzip-compressed.
    gzip_body: bytes

    def body(self) -> bytes:
        return zlib.decompress(self.gzip_body, wbits=31)


def read_entry(identity: str, fence: str) -> CachedResponse | None:
    """The entry stored for ``identity`` if it was computed at ``fence``."""

    key = (identity, fence)
    with _read_lock:
        pending = _inflight_reads.get(key)
        leader = pending is None
        if pending is None:
            pending = Future()
            _inflight_reads[key] = pending
    if not leader:
        try:
            return pending.result(timeout=_READ_WAIT_SECONDS)
        except FutureTimeoutError:
            return None
    try:
        result = _read_entry(identity, fence)
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    else:
        pending.set_result(result)
        return result
    finally:
        with _read_lock:
            _inflight_reads.pop(key, None)


def _read_entry(identity: str, fence: str) -> CachedResponse | None:

    if _tripped():
        return None
    try:
        raw = cast(bytes | None, read_client().get(_entry_key(identity)))
    except redis.RedisError:
        _trip()
        logger.warning("Read cache unavailable; bypassing it briefly", exc_info=True)
        return None
    try:
        if not raw or raw[:4] != _MAGIC:
            return None
        (header_length,) = struct.unpack(">I", raw[4:8])
        header = json.loads(raw[8 : 8 + header_length])
        if header.get("fence") != fence:
            return None
        return CachedResponse(
            etag=str(header["etag"]),
            details=dict(header.get("details") or {}),
            gzip_body=raw[8 + header_length :],
        )
    except (ValueError, KeyError, TypeError, struct.error):
        logger.warning("Read cache entry unreadable", exc_info=True)
        return None


#: Bytes read to find an entry's fence without its body; headers are far smaller.
_HEADER_PROBE_BYTES = 2048


def current_identities(entries: Sequence[tuple[str, str]]) -> set[str]:
    """The identities of ``(identity, fence)`` pairs stored at that fence.

    Reads only each entry's header, in one round trip, so checking many entries
    costs no body transfer. An unreadable or oversized header counts as not current.
    """

    if not entries or _tripped():
        return set()
    try:
        pipeline = read_client().pipeline(transaction=False)
        for identity, _fence in entries:
            pipeline.getrange(_entry_key(identity), 0, _HEADER_PROBE_BYTES - 1)
        heads = cast(list[bytes], pipeline.execute())
    except redis.RedisError:
        _trip()
        logger.warning("Read cache unavailable; bypassing it briefly", exc_info=True)
        return set()
    current = set()
    for (identity, fence), head in zip(entries, heads, strict=True):
        try:
            if head[:4] != _MAGIC:
                continue
            (length,) = struct.unpack(">I", head[4:8])
            if 8 + length <= len(head) and json.loads(head[8 : 8 + length]).get("fence") == fence:
                current.add(identity)
        except (ValueError, struct.error):
            continue
    return current


def touch_due(identity: str) -> bool:
    """Whether a hit on ``identity`` should now be recorded; true at most once per window.

    Process-local, so a hot entry costs one Redis call per window per process, not
    one per hit. The memory is bounded; clearing it only makes the next hits touch.
    """

    now = time.monotonic()
    last = _touched.get(identity)
    if last is not None and now - last < settings.read_cache_touch_seconds:
        return False
    if len(_touched) >= _MAX_TOUCH_MEMORY:
        _touched.clear()
    _touched[identity] = now
    return True


def touch(identity: str) -> None:
    """Record a hit: move the entry to the most recently hit end and renew its TTL.

    ``XX`` keeps an entry that was evicted in between from reappearing in the
    recency index without its bytes.
    """

    if _tripped():
        return
    ttl = settings.read_cache_ttl_seconds
    try:
        pipeline = write_client().pipeline(transaction=False)
        pipeline.zadd(_LRU_KEY, {identity: time.time()}, xx=True)
        pipeline.expire(_entry_key(identity), ttl)
        pipeline.expire(_spec_key(identity), ttl)
        pipeline.expire(_LRU_KEY, 2 * ttl)
        pipeline.expire(_SIZES_KEY, 2 * ttl)
        pipeline.expire(_USED_KEY, 2 * ttl)
        pipeline.execute()
    except redis.RedisError:
        _trip()
        logger.warning("Read cache touch skipped", exc_info=True)


def _evict(client: redis.Redis, protect: str, need: int) -> int:
    """Evict least recently hit entries until ``need`` bytes are freed; bytes freed.

    Each victim is claimed by ``ZREM``, which only one evictor wins, so concurrent
    writers never free the same entry twice.
    """

    freed = 0
    attempts = 0
    while freed < need and attempts < _MAX_EVICTIONS:
        victims = [
            member.decode()
            for member in cast(list[bytes], client.zrange(_LRU_KEY, 0, _EVICT_BATCH - 1))
            if member.decode() != protect
        ]
        if not victims:
            break
        for victim in victims:
            attempts += 1
            if not client.zrem(_LRU_KEY, victim):
                continue
            size = int(cast(bytes | None, client.hget(_SIZES_KEY, victim)) or 0)
            pipeline = client.pipeline(transaction=False)
            pipeline.unlink(_entry_key(victim), _spec_key(victim))
            pipeline.hdel(_SIZES_KEY, victim)
            pipeline.execute()
            client.decrby(_USED_KEY, size)
            freed += size
            if freed >= need:
                break
    return freed


def _reserve(client: redis.Redis, identity: str, charge: int) -> bool:
    """Charge ``charge`` bytes to the global budget, evicting to make room.

    False when the entry cannot fit even with everything else evicted. The counter
    is approximate by design: concurrent writers can overshoot by a request or two,
    and ``reconcile`` corrects drift from expiry.
    """

    budget = settings.read_cache_global_budget_bytes
    previous = int(cast(bytes | None, client.hget(_SIZES_KEY, identity)) or 0)
    used = int(cast(int, client.incrby(_USED_KEY, charge - previous)))
    if used > budget:
        used -= _evict(client, identity, used - budget)
    if used > budget:
        client.incrby(_USED_KEY, previous - charge)
        return False
    return True


def write_entry(
    *,
    identity: str,
    fence: str,
    etag: str,
    details: dict[str, Any],
    gzip_body: bytes,
    spec: dict[str, Any] | None = None,
    recent: bool = True,
) -> bool:
    """Store an entry (and its spec) if it fits the entry cap, evicting to fit the budget.

    ``recent`` is true for a response a visitor just asked for, which makes the
    entry the most recently hit. A recomputation by the refresher passes false: it
    keeps the entry's recency, so an entry nobody reads again ages out of the
    refresh window instead of being renewed by the refresher forever.
    """

    if _tripped():
        return False
    header = json.dumps(
        {"fence": fence, "etag": etag, "details": details}, separators=(",", ":")
    ).encode()
    packed = _MAGIC + struct.pack(">I", len(header)) + header + gzip_body
    if len(packed) > settings.read_cache_max_entry_bytes:
        return False
    spec_bytes = json.dumps({**(spec or {}), "fence": fence}, separators=(",", ":")).encode()
    charge = len(packed) + len(spec_bytes) + _KEY_OVERHEAD_BYTES
    client = write_client()
    ttl = settings.read_cache_ttl_seconds
    try:
        if not _reserve(client, identity, charge):
            return False
        try:
            pipeline = client.pipeline(transaction=False)
            pipeline.set(_entry_key(identity), packed, ex=ttl)
            if spec is not None:
                pipeline.set(_spec_key(identity), spec_bytes, ex=ttl)
            pipeline.hset(_SIZES_KEY, identity, str(charge))
            pipeline.zadd(_LRU_KEY, {identity: time.time()}, nx=not recent)
            pipeline.expire(_LRU_KEY, 2 * ttl)
            pipeline.expire(_SIZES_KEY, 2 * ttl)
            pipeline.expire(_USED_KEY, 2 * ttl)
            pipeline.execute()
        except redis.RedisError:
            client.incrby(_USED_KEY, -charge)
            raise
        return True
    except redis.RedisError:
        _trip()
        logger.warning("Read cache write skipped", exc_info=True)
        return False


def recent_specs(*, within_seconds: int, limit: int) -> list[dict[str, Any]]:
    """Specs of entries hit within ``within_seconds``, most recently hit first.

    Entries whose last refresh failed are left out until their backoff ends.
    """
    from backend.modules.ontology.read_cache.refresh_rotation import recent_specs as load_recent

    return load_recent(within_seconds=within_seconds, limit=limit)[0]


def forget(identity: str) -> None:
    """Drop an entry, its spec and its accounting; used when it must not be refreshed."""

    try:
        client = write_client()
        size = int(cast(bytes | None, client.hget(_SIZES_KEY, identity)) or 0)
        pipeline = client.pipeline(transaction=False)
        pipeline.unlink(_entry_key(identity), _spec_key(identity))
        pipeline.hdel(_SIZES_KEY, identity)
        pipeline.zrem(_LRU_KEY, identity)
        pipeline.execute()
        if size:
            client.decrby(_USED_KEY, size)
    except redis.RedisError:
        logger.warning("Read cache forget skipped", exc_info=True)


def mark_refresh_failed(identity: str) -> None:
    """Keep ``identity`` out of the refresher for a while after it failed."""

    try:
        write_client().set(_failure_key(identity), "1", ex=_FAILURE_BACKOFF_SECONDS)
    except redis.RedisError:
        logger.warning("Read cache failure mark skipped", exc_info=True)


def acquire_lease(scope: str, seconds: int) -> bool:
    """Whether this caller now holds the ``scope`` lease; false if held or Redis is down."""

    try:
        return bool(write_client().set(_lease_key(scope), "1", nx=True, ex=seconds))
    except redis.RedisError:
        logger.warning("Read cache lease unavailable", exc_info=True)
        return False


def release_lease(scope: str) -> None:
    try:
        write_client().delete(_lease_key(scope))
    except redis.RedisError:
        logger.warning("Read cache lease release skipped", exc_info=True)


def reconcile() -> int | None:
    """Re-measure the keyspace and reset the counter and indexes to it; returns bytes.

    Entries expire by TTL without telling the counter or the recency index; this
    brings both back to what Redis actually holds. A failure leaves them as they were.
    """

    client = write_client()
    try:
        sizes: dict[str, int] = {}
        batch: list[bytes] = []

        def flush() -> None:
            pipeline = client.pipeline(transaction=False)
            for key in batch:
                identity = key.decode().rsplit(":", 1)[-1]
                pipeline.strlen(key)
                pipeline.strlen(_spec_key(identity))
            results = pipeline.execute(raise_on_error=False)
            for index, key in enumerate(batch):
                entry, spec = results[2 * index], results[2 * index + 1]
                if isinstance(entry, int) and isinstance(spec, int):
                    sizes[key.decode().rsplit(":", 1)[-1]] = entry + spec + _KEY_OVERHEAD_BYTES
            batch.clear()

        for key in client.scan_iter(match=f"{_PREFIX}:e:*", count=_SCAN_BATCH):
            batch.append(key)
            if len(batch) >= _SCAN_BATCH:
                flush()
        flush()
        total = sum(sizes.values())
        ttl = settings.read_cache_ttl_seconds
        indexed = {member.decode() for member in cast(list[bytes], client.zrange(_LRU_KEY, 0, -1))}
        gone = indexed - set(sizes)
        unindexed = set(sizes) - indexed
        pipeline = client.pipeline(transaction=False)
        pipeline.delete(_SIZES_KEY)
        if sizes:
            pipeline.hset(_SIZES_KEY, mapping=cast(Any, sizes))
        for member in gone:
            pipeline.zrem(_LRU_KEY, member)
        if unindexed:
            pipeline.zadd(_LRU_KEY, dict.fromkeys(unindexed, time.time()), nx=True)
        pipeline.set(_USED_KEY, total, ex=2 * ttl)
        pipeline.execute()
        return total
    except redis.RedisError:
        logger.warning("Read cache reconcile skipped", exc_info=True)
        return None


__all__ = [
    "CachedResponse",
    "acquire_lease",
    "compress",
    "current_identities",
    "forget",
    "mark_refresh_failed",
    "read_client",
    "read_entry",
    "recent_specs",
    "reconcile",
    "release_lease",
    "touch",
    "touch_due",
    "write_client",
    "write_entry",
]
