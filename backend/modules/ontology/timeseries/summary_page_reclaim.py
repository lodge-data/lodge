"""Reclaim idle, derived summary page blobs when the shared cache is full."""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, cast

import redis

logger = logging.getLogger(__name__)
_PREFIX = "ontology:timeseries-summary:v12:budget:"
_CURSOR = _PREFIX + "page-reclaim-cursor"
_BACKOFF = _PREFIX + "page-reclaim-backoff"
_LOCK = _PREFIX + "page-reclaim-lock"
MEASURED_KEY = _PREFIX + "measured"
_PAGE_PATTERN = "ontology:timeseries-summary:v12*:cohort-pages-data:*"
_PAGE_KEY = re.compile(
    rb"^ontology:timeseries-summary:v12(?:-open)?:.+:cohort-pages-data:[0-9a-f]{32}$"
)
_SCAN_COUNT = 512
_MAX_SCANS = 8
_MAX_CANDIDATES = 32
_MAX_EVICTIONS = 16
_MAX_RECLAIM_BYTES = 8 * 1024 * 1024
_IDLE_SECONDS = 60
_BACKOFF_SECONDS = 30
_LOCK_SECONDS = 15
_UNLOCK = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) else return 0 end"
)

# These token-named blobs are complete, derived pages. Readers validate every
# chunk and fall back to the durable projection when a blob disappears. Check
# idleness and remove one blob in the same operation, so a concurrent read
# cannot make a recently used blob eligible between the check and deletion.
_EVICT = """
local idle = redis.call('object', 'idletime', KEYS[1])
if not idle or idle < tonumber(ARGV[1]) then return 0 end
if redis.call('get', KEYS[4]) ~= 'done' then return 0 end
local manifest_idle = redis.call('object', 'idletime', KEYS[3])
if manifest_idle and manifest_idle < tonumber(ARGV[1]) then return 0 end
local bytes = redis.call('strlen', KEYS[1])
if bytes > tonumber(ARGV[3]) then return 0 end
local used = tonumber(redis.call('get', KEYS[2]) or '0')
if used < bytes then return 0 end
if redis.call('del', KEYS[1]) == 0 then return 0 end
redis.call('set', KEYS[2], used - bytes, 'EX', ARGV[2])
return bytes
"""


def reclaim_idle_pages(client: redis.Redis, needed: int, *, used_key: str, ttl: int) -> int:
    """Free at most a bounded scan's idle page blobs; leave other Redis keys alone."""
    if needed <= 0 or needed > _MAX_RECLAIM_BYTES:
        return 0
    token = uuid.uuid4().hex
    locked = False
    try:
        if client.get(MEASURED_KEY) not in (b"done", "done"):
            return 0
        if client.exists(_BACKOFF):
            return 0
        locked = bool(client.set(_LOCK, token, nx=True, ex=_LOCK_SECONDS))
        if not locked:
            return 0
        saved = cast(Any, client.get(_CURSOR)) or b"0:0"
        value = saved.decode() if isinstance(saved, bytes) else str(saved)
        parts = value.split(":", 1)
        cursor = int(parts[0])
        offset = int(parts[1]) if len(parts) == 2 else 0
        if cursor < 0 or offset < 0:
            raise ValueError("Invalid summary page reclamation cursor")
        freed = 0
        evictions = 0
        candidates = 0
        stopped = False
        for _ in range(_MAX_SCANS):
            start_cursor = cursor
            next_cursor, keys = cast(
                tuple[int, list[Any]],
                client.scan(cursor=cursor, match=_PAGE_PATTERN, count=_SCAN_COUNT),
            )
            for index in range(offset, len(keys)):
                raw_key = keys[index]
                key = raw_key if isinstance(raw_key, bytes) else str(raw_key).encode()
                if not _PAGE_KEY.fullmatch(key):
                    continue
                candidates += 1
                manifest = key.rsplit(b":cohort-pages-data:", 1)[0] + b":cohort-pages"
                size = int(
                    cast(Any, client.eval)(
                        _EVICT,
                        4,
                        key,
                        used_key,
                        manifest,
                        MEASURED_KEY,
                        str(_IDLE_SECONDS),
                        str(ttl),
                        str(_MAX_RECLAIM_BYTES - freed),
                    )
                )
                if size:
                    freed += size
                    evictions += 1
                if (
                    freed >= needed
                    or evictions >= _MAX_EVICTIONS
                    or candidates >= _MAX_CANDIDATES
                ):
                    cursor, offset = (
                        (start_cursor, index + 1)
                        if index + 1 < len(keys)
                        else (next_cursor, 0)
                    )
                    stopped = True
                    break
            if stopped:
                break
            cursor, offset = next_cursor, 0
            if cursor == 0:
                break
        client.set(_CURSOR, f"{cursor}:{offset}", ex=ttl)
        if freed < needed and cursor == 0 and offset == 0:
            client.set(_BACKOFF, "1", nx=True, ex=_BACKOFF_SECONDS)
        return freed
    except (OSError, redis.RedisError, TypeError, ValueError):
        logger.warning("Idle summary page reclamation unavailable", exc_info=True)
        return 0
    finally:
        if locked:
            try:
                client.eval(_UNLOCK, 1, _LOCK, token)
            except (OSError, redis.RedisError):
                logger.warning("Summary page reclamation lock release failed", exc_info=True)


__all__ = ["reclaim_idle_pages"]
