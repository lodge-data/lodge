"""Shared Redis client helper.

Extracted so both workers and core modules (like PipelineOps) can use it
without circular imports.
"""

import redis

from backend.config import settings

# How long staged upload bytes persist in Redis before they expire.
# Must outlast the longest worker `time_limit` for any actor that
# consumes a staged blob (see backend/workers/ingest.py) — otherwise
# a slow ingest could find its bytes evicted mid-run. Both the
# document-upload and datatable-upload async paths share this TTL.
STAGING_TTL_SECONDS = 3600

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    """Return a process-local Redis client, creating it lazily."""
    global _client
    if _client is None:
        _client = redis.from_url(settings.redis_url)
    return _client


def apply_if_token(
    client: redis.Redis, key: str, token: str, *, expire_seconds: int | None = None
) -> bool:
    """Renew (``expire_seconds``) or delete ``key`` only while it still holds ``token``.

    Compare-and-change under WATCH: a key replaced by a newer owner mid-check
    is left as it is. Returns whether the change was applied.
    """
    with client.pipeline() as pipe:
        try:
            pipe.watch(key)
            if pipe.get(key) != token.encode():
                return False
            pipe.multi()
            if expire_seconds is None:
                pipe.delete(key)
            else:
                pipe.expire(key, expire_seconds)
            pipe.execute()
        except redis.WatchError:
            return False
    return True
