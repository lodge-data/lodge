"""A global byte budget for the summary cache in Redis.

Redis is small, shared with the job broker, and runs ``noeviction``: once it is
full every write fails, broker enqueues included. Each large summary write is
charged against this budget. When enabled, idle derived pages can be reclaimed
before a write is skipped. Reads fall back to Postgres, which holds the durable copy.

The running total is approximate by design. Writers charge what they write;
the scheduled sweep re-measures the real keyspace (``measure``) so
expiry and any drift are corrected by periodic measurement. A missing total
disables writes until the next measurement because persisted keys can outlive
the counter. Reclamation also requires a completed measurement.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from typing import Any, cast

import redis

from backend.config import settings
from backend.modules.ontology.timeseries.summary_page_reclaim import (
    MEASURED_KEY,
    reclaim_idle_pages,
)

logger = logging.getLogger(__name__)

KEY_PREFIX = "ontology:timeseries-summary:v12:"
_OPEN_KEY_PREFIX = "ontology:timeseries-summary:v12-open:"
_USED_KEY = f"{KEY_PREFIX}budget:used"
_MEASURED_KEY = MEASURED_KEY
_USED_TTL_SECONDS = 900
_MEASURE_INTERVAL_SECONDS = 300
_SCAN_BATCH = 1_000
_MAX_WRITE_BYTES = 16 * 1024 * 1024
_MAX_WRITE_KEYS = 500


def write(client: redis.Redis, entries: Mapping[str, bytes | str], *, ttl: int) -> bool:
    """Publish entries and their budget charge in one Redis operation."""
    encoded = [
        (key, value.encode() if isinstance(value, str) else value)
        for key, value in entries.items()
    ]
    size = sum(len(value) for _, value in encoded)
    if not encoded:
        return True
    if size > _MAX_WRITE_BYTES or len(encoded) > _MAX_WRITE_KEYS:
        return False

    def attempt() -> int:
        return int(
            cast(Any, client.eval)(
                "local value = redis.call('GET', KEYS[1]); "
                "if not value then return -1 end; "
                "local used = tonumber(value); "
                "local size = tonumber(ARGV[1]); "
                "if used + size > tonumber(ARGV[2]) then return 0 end; "
                "redis.call('SET', KEYS[1], used + size, 'EX', ARGV[3]); "
                "for i = 2, #KEYS do redis.call('SET', KEYS[i], ARGV[i + 3], 'EX', ARGV[4]) end; "
                "return 1",
                1 + len(encoded),
                _USED_KEY,
                *(key for key, _ in encoded),
                str(size),
                str(settings.ontology_summary_redis_budget_bytes),
                str(_USED_TTL_SECONDS),
                str(ttl),
                *(value for _, value in encoded),
            )
        )

    outcome = attempt()
    if outcome > 0:
        return True
    if outcome < 0:
        return False
    budget = settings.ontology_summary_redis_budget_bytes
    if size > budget or not settings.ontology_summary_page_reclaim_enabled:
        return False
    used = int(cast(Any, client.get(_USED_KEY)) or 0)
    reclaim_idle_pages(client, used + size - budget, used_key=_USED_KEY, ttl=_USED_TTL_SECONDS)
    return attempt() > 0


def measure_if_due(client: redis.Redis) -> int | None:
    """Re-measure the summary keyspace at most once per interval; returns bytes."""

    token = uuid.uuid4().hex
    acquired = cast(Any, client.eval)(
        "if not redis.call('SET', KEYS[2], ARGV[1], 'NX', 'EX', ARGV[2]) then return nil end; "
        "return redis.call('GET', KEYS[1]) or '0'",
        2,
        _USED_KEY,
        _MEASURED_KEY,
        token,
        str(_MEASURE_INTERVAL_SECONDS),
    )
    if acquired is None:
        return None
    before = int(acquired)
    total = 0
    batch: list[bytes] = []

    def flush() -> int:
        pipeline = client.pipeline(transaction=False)
        for key in batch:
            pipeline.strlen(key)
        sizes = pipeline.execute(raise_on_error=False)
        batch.clear()
        return sum(size for size in sizes if isinstance(size, int))

    for prefix in (KEY_PREFIX, _OPEN_KEY_PREFIX):
        for key in client.scan_iter(match=f"{prefix}*", count=_SCAN_BATCH):
            if key.startswith(f"{KEY_PREFIX}budget:".encode()):
                continue
            batch.append(key)
            if len(batch) >= _SCAN_BATCH:
                total += flush()
    total += flush()
    # Reclaimers only evict after this scan publishes "done". Preserve writes
    # made during the scan and refuse to publish if another scan took its lease.
    published = client.eval(
        "local now = tonumber(redis.call('GET', KEYS[1]) or '0'); "
        "if redis.call('GET', KEYS[2]) ~= ARGV[4] then return 0 end; "
        "local delta = math.max(0, now - tonumber(ARGV[1])); "
        "redis.call('SET', KEYS[1], tonumber(ARGV[2]) + delta, 'EX', ARGV[3]); "
        "redis.call('SET', KEYS[2], 'done', 'EX', ARGV[5]); return 1",
        2,
        _USED_KEY,
        _MEASURED_KEY,
        str(before),
        str(total),
        str(_USED_TTL_SECONDS),
        token,
        str(_MEASURE_INTERVAL_SECONDS),
    )
    if not published:
        logger.warning("Summary cache measurement lease expired before publication")
        return None
    logger.info(
        "Summary cache keyspace: %d bytes of a %d byte budget",
        total,
        settings.ontology_summary_redis_budget_bytes,
    )
    return total


__all__ = ["KEY_PREFIX", "measure_if_due", "write"]
