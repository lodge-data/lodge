"""Fixed-window request counters in Redis, shared by every replica.

Keys hold a SHA-256 digest of each identifier, never the identifier, so an
address or email never lands in Redis. All counters of one call move in one
pipeline round trip. A Redis failure propagates: each caller decides whether
to refuse, and the security-sensitive ones do.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Sequence
from dataclasses import dataclass

from backend.core.clients import redis as redis_clients


@dataclass(frozen=True)
class WindowCounts:
    #: Each identifier's count in this window, this request included.
    counts: list[int]
    #: Seconds until the window ends and the counts start again.
    resets_in: int


def count_in_window(
    namespace: str, identifiers: Sequence[str], *, window_seconds: int
) -> WindowCounts:
    """Count one request against each identifier in the current window."""

    now = time.time()
    bucket = int(now // window_seconds)
    pipe = redis_clients.get_redis().pipeline(transaction=False)
    for identifier in identifiers:
        digest = hashlib.sha256(identifier.encode()).hexdigest()
        key = f"lodge:ratelimit:{namespace}:{window_seconds}:{digest}:{bucket}"
        pipe.incr(key)
        pipe.expire(key, window_seconds + 60)
    replies = pipe.execute()
    return WindowCounts(
        counts=[int(count) for count in replies[0::2]],
        resets_in=max(1, int((bucket + 1) * window_seconds - now)),
    )


__all__ = ["WindowCounts", "count_in_window"]
