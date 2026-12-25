"""Per-source ceilings on message rate and daily volume, shared by HTTP and MQTT.

Counters live in Redis and are charged atomically per batch, in the same fixed-window
style as the API-key limiter (``backend.modules.api_keys.rate_limit``) but incremented
by the batch size: messages per minute and bytes per UTC day. A batch that would
exceed either ceiling is refused whole and its charge is returned, so a sender that
backs off and retries is not penalized twice. Like the API-key limiter this fails open
when Redis is unavailable: a Redis outage must not stop plant data.

The ceilings are deployment settings, not source settings, so a tenant cannot raise
its own.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

from backend.config import settings

logger = logging.getLogger(__name__)
THROTTLED_PREFIX = "Throttled"
_NAMESPACE = "lodge:machine_intake"
_MINUTE_TTL = 120
_DAY_TTL = 2 * 86400


@dataclass(frozen=True)
class Admission:
    admitted: bool
    reason: str = ""
    retry_after: int = 0


def admit(
    source_id: uuid.UUID,
    messages: int,
    size_bytes: int,
    *,
    now: float | None = None,
    redis_client: Any = None,
) -> Admission:
    moment = time.time() if now is None else now
    minute_key = f"{_NAMESPACE}:rate:{source_id}:{int(moment // 60)}"
    day_key = f"{_NAMESPACE}:bytes:{source_id}:{int(moment // 86400)}"
    try:
        client = redis_client
        if client is None:
            from backend.core.clients.redis import get_redis

            client = get_redis()
        return _charge(client, minute_key, day_key, messages, size_bytes, moment)
    except Exception as exc:  # noqa: BLE001 - fail open, like the API-key limiter
        logger.warning("machine intake limiter unavailable: %s; admitting", exc)
        return Admission(True)


def _charge(
    client: Any, minute_key: str, day_key: str, messages: int, size_bytes: int, moment: float
) -> Admission:
    per_minute = settings.machine_intake_messages_per_minute
    per_day = settings.machine_intake_daily_bytes
    pipe = client.pipeline(transaction=False)
    pipe.incrby(minute_key, messages)
    pipe.expire(minute_key, _MINUTE_TTL)
    pipe.incrby(day_key, size_bytes)
    pipe.expire(day_key, _DAY_TTL)
    minute_total, _, day_total, _ = pipe.execute()
    if int(minute_total) > per_minute:
        _refund(client, minute_key, day_key, messages, size_bytes)
        return Admission(
            False,
            f"{THROTTLED_PREFIX}: this source exceeded {per_minute} messages per minute. "
            "Send less often or in smaller bursts.",
            int(60 - moment % 60) + 1,
        )
    if int(day_total) > per_day:
        _refund(client, minute_key, day_key, messages, size_bytes)
        return Admission(
            False,
            f"{THROTTLED_PREFIX}: this source reached its daily volume of {per_day} bytes. "
            "It resumes at 00:00 UTC.",
            int(86400 - moment % 86400) + 1,
        )
    return Admission(True)


def _refund(client: Any, minute_key: str, day_key: str, messages: int, size_bytes: int) -> None:
    pipe = client.pipeline(transaction=False)
    pipe.decrby(minute_key, messages)
    pipe.decrby(day_key, size_bytes)
    pipe.execute()


__all__ = ["THROTTLED_PREFIX", "Admission", "admit"]
