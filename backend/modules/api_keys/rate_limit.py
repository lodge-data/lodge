"""Per-API-key rate limiter backed by Redis minute-bucket counters.

Algorithm: fixed-window-per-minute. Each request increments a
counter keyed on ``(api_key_id, floor(now_unix / 60))`` and
checks against the key's ``rate_limit_per_minute``. INCR is
atomic under Redis; the first INCR in a new bucket also sets a
70-second TTL (10-second grace past the minute roll-over) so
stale buckets eventually expire. A brand-new bucket's INCR
returns 1, so the check always admits the first request within
the limit.

Design notes:

- **Fixed window, not sliding**: a leaky-bucket or token-bucket
  implementation is marginally more accurate at the boundary but
  requires a Lua script and more state per key. The fixed window
  is good enough for the "stop a broken CI script from
  hammering us" use case, which is what per-key limits are for;
  sub-second precision doesn't matter here.
- **Fails open on Redis unavailability**: a Redis outage MUST
  NOT make every API-key-authenticated request 503. The
  enforcer logs a warning and admits the request — same posture
  as the notifications/Slack dispatchers, which also fail open
  on transient infrastructure problems.
- **0 / negative limits**: the enforcer's contract is "admit up
  to N per minute". N=0 means admit zero — effectively freezing
  the key without revoking it. Negative N is treated the same.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# 70s bucket TTL: the minute bucket lives from ``floor(t/60)*60``
# to +59s, and the TTL gives a 10s grace buffer past the next
# bucket's start so concurrent writes near the roll-over can't
# race the TTL expiry.
_BUCKET_TTL_SECONDS = 70

# Key namespace: one logical counter per (key_id, minute). The
# trailing ``:{minute}`` makes each bucket its own Redis entry,
# so the TTL expires naturally and we never need a sweeper.
_KEY_NAMESPACE = "lodge:ratelimit:api_key"


@dataclass(frozen=True)
class RateLimitCheck:
    """Outcome of a single :func:`check_rate_limit` call.

    ``admitted`` is the authoritative decision. ``retry_after``
    is the advisory seconds to wait before retrying — always a
    positive int, rounded up, and passed straight to the HTTP
    ``Retry-After`` header on 429 responses. ``limit`` /
    ``remaining`` surface the window state for callers that want
    to set ``X-RateLimit-*`` headers (not stamped here;
    they can be layered on later without a schema change).
    """

    admitted: bool
    limit: int
    remaining: int
    retry_after: int


def _bucket_key(key_id: uuid.UUID, minute: int) -> str:
    return f"{_KEY_NAMESPACE}:{key_id}:{minute}"


def check_rate_limit(
    key_id: uuid.UUID,
    limit: Optional[int],
    *,
    now: Optional[float] = None,
    redis_client=None,
) -> RateLimitCheck:
    """Increment the key's current-minute counter and decide.

    ``limit`` is the per-minute cap from ``ApiKey.rate_limit_per_minute``.
    Passing ``None`` short-circuits with ``admitted=True`` — the
    auth path calls this on every exk_-authed request, so the
    common case (no configured limit) MUST be cheap: no Redis
    round-trip, no allocation beyond the result dataclass.

    ``redis_client`` is injectable for tests; callers leave it
    unset in production so the shared process-local client is
    used.
    """
    # Short-circuit: no limit → no counter increment. Keeps the
    # zero-config path free from Redis dependency.
    if limit is None:
        return RateLimitCheck(admitted=True, limit=0, remaining=0, retry_after=0)

    # Clamp to non-negative: ``limit <= 0`` is documented as
    # "admit 0" (effectively freeze the key). We don't even need
    # to touch Redis for that case — the decision is constant.
    if limit <= 0:
        return RateLimitCheck(
            admitted=False,
            limit=limit,
            remaining=0,
            retry_after=_seconds_to_next_minute(now or time.time()),
        )

    current_time = now or time.time()
    minute = int(current_time // 60)
    bucket = _bucket_key(key_id, minute)

    client = redis_client
    if client is None:
        try:
            from backend.core.clients.redis import get_redis

            client = get_redis()
        except Exception as e:  # noqa: BLE001
            # Fails open: Redis import/connect failure shouldn't
            # brick authenticated traffic.
            logger.warning("rate limiter Redis unavailable: %s; admitting", e)
            return RateLimitCheck(admitted=True, limit=limit, remaining=limit, retry_after=0)

    try:
        # Pipeline INCR + EXPIRE in one round-trip. ``nx=True``
        # sets the TTL only on the first call (when the bucket
        # is fresh), avoiding N-1 wasted EXPIRE commands per
        # bucket under sustained traffic. Correctness doesn't
        # depend on the TTL strategy because each minute uses a
        # distinct bucket key, but this is a cheap Redis-traffic
        # win.
        pipe = client.pipeline(transaction=False)
        pipe.incr(bucket)
        try:
            pipe.expire(bucket, _BUCKET_TTL_SECONDS, nx=True)
        except TypeError:
            # redis-py versions before 4.2 don't accept ``nx``; fall
            # back to unconditional EXPIRE — harmless re-set.
            pipe.expire(bucket, _BUCKET_TTL_SECONDS)
        count, _expire_ok = pipe.execute()
        count = int(count)
    except Exception as e:  # noqa: BLE001
        # Same fail-open posture for runtime errors.
        logger.warning("rate limiter Redis pipe failed: %s; admitting", e)
        return RateLimitCheck(admitted=True, limit=limit, remaining=limit, retry_after=0)

    remaining = max(0, limit - count)
    if count > limit:
        return RateLimitCheck(
            admitted=False,
            limit=limit,
            remaining=0,
            retry_after=_seconds_to_next_minute(current_time),
        )
    return RateLimitCheck(
        admitted=True,
        limit=limit,
        remaining=remaining,
        retry_after=0,
    )


def _seconds_to_next_minute(now: float) -> int:
    """Round-up seconds to the start of the next minute bucket —
    the earliest moment the counter will reset."""
    seconds_into_minute = now - (int(now) // 60) * 60
    return max(1, int(60 - seconds_into_minute) + 1)


__all__ = ["RateLimitCheck", "check_rate_limit"]
