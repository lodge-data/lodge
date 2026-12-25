"""Real-user timing aggregates reported by app workspace hosts.

The server already times its own handlers. What a visitor actually waits for
also includes the transfer through the host bridge, the JSON parse inside the
app frame, and the first render, none of which the server can see. The host
measures those and reports aggregates here.

The shape and merge rules live in ``runtime_timing_report``; this module only
persists what they accept.

Storage is one small Redis hash per workspace and branch. The production Redis
is shared with the job broker and runs with ``noeviction``, so every write is
bounded: a byte budget for the whole hash, a size cap per bucket, a TTL on the
key, and a skipped write (never a failed request) when any bound would be
exceeded or Redis errors.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, cast

import redis as redis_lib

import backend.core.clients.redis as redis_client
from backend.core.project_branches.namespace import current_project_branch_namespace
from backend.modules.app_workspaces.runtime_timing_report import (
    HISTOGRAM_BOUNDS_MS,
    MAX_PAYLOAD_BYTES,
    TimingPayloadError,
    merge_into,
    merge_marks,
    normalize_payload,
    summarize,
)

logger = logging.getLogger(__name__)

# The rolling window is bucketed at five minutes. A one-minute bucket holds so
# few requests per app that its p95 is noise, and it would cost five times the
# Redis memory for the same 24 hours.
BUCKET_SECONDS = 300
WINDOW_SECONDS = 24 * 60 * 60
# Outlives the window so a quiet app keeps its last day; refreshed on write.
KEY_TTL_SECONDS = WINDOW_SECONDS + 60 * 60

# One stored bucket, and the whole hash for one workspace and branch. Writes
# that would pass either are skipped.
MAX_BUCKET_BYTES = 12 * 1024
MAX_WORKSPACE_BYTES = 768 * 1024

_WRITE_ATTEMPTS = 3

_BUCKET_PREFIX = "b:"
_MARKS_FIELD = "marks"
_BYTES_FIELD = "_bytes"


def _key(workspace_id: uuid.UUID) -> str:
    """Namespace the hash per branch, as the diagnostics slot is."""

    return f"lodge:app-workspace:timings:{current_project_branch_namespace()}:{workspace_id}"


def _encode(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"))


def _decode(raw: Any) -> Any:
    if raw is None:
        return None
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    try:
        return json.loads(text)
    except ValueError:
        return None


def _field_cost(field: str, value: str | None) -> int:
    return 0 if value is None else len(field) + len(value.encode("utf-8"))


def _bucket_field(epoch_seconds: float) -> str:
    return f"{_BUCKET_PREFIX}{int(epoch_seconds // BUCKET_SECONDS) * BUCKET_SECONDS}"


def store_timings(
    workspace_id: uuid.UUID,
    payload: Any,
    *,
    now: float | None = None,
) -> bool:
    """Fold one report into the rolling window.

    Raises ``TimingPayloadError`` for a report the server will not accept (the
    caller turns that into a 422). Every storage problem, including a Redis
    error, an exhausted budget, or losing the optimistic-write race, drops the
    sample and returns False: telemetry must never fail the visitor's request.
    """

    report = normalize_payload(payload)
    if len(_encode(report)) > MAX_PAYLOAD_BYTES:
        raise TimingPayloadError("the report is too large")
    timestamp = time.time() if now is None else now
    key = _key(workspace_id)
    field = _bucket_field(timestamp)
    try:
        client = redis_client.get_redis()
        for _ in range(_WRITE_ATTEMPTS):
            try:
                if _write_once(client, key, field, report, timestamp):
                    return True
                return False
            except redis_lib.WatchError:
                continue
        logger.info("Dropped app timing sample for %s after write contention", workspace_id)
    except Exception:  # noqa: BLE001 - telemetry must never break a request
        logger.warning("Could not store app timings for %s", workspace_id, exc_info=True)
    return False


def _write_once(
    client: redis_lib.Redis,
    key: str,
    field: str,
    report: dict[str, Any],
    timestamp: float,
) -> bool:
    with client.pipeline() as pipe:
        pipe.watch(key)
        raw_bucket, raw_marks, raw_total = cast(
            list[Any], pipe.hmget(key, [field, _MARKS_FIELD, _BYTES_FIELD])
        )
        stale: list[tuple[str, int]] = []
        if raw_bucket is None:
            cutoff = int(timestamp) - WINDOW_SECONDS
            expired = [
                text
                for text in (_text(name) or "" for name in cast(list[Any], pipe.hkeys(key)))
                if text.startswith(_BUCKET_PREFIX) and int(text[len(_BUCKET_PREFIX) :]) < cutoff
            ]
            if expired:
                for text, value in zip(
                    expired, cast(list[Any], pipe.hmget(key, expired)), strict=True
                ):
                    stale.append((text, _field_cost(text, _text(value))))
        bucket = _decode(raw_bucket) or {}
        if not merge_into(bucket, report):
            return False
        encoded_bucket = _encode(bucket)
        if len(encoded_bucket) > MAX_BUCKET_BYTES:
            return False
        marks = merge_marks(_decode(raw_marks) or {}, report)
        encoded_marks = _encode(marks)

        old_bucket = _text(raw_bucket)
        old_marks = _text(raw_marks)
        total = int(raw_total or 0) - sum(cost for _, cost in stale)
        total += _field_cost(field, encoded_bucket) - _field_cost(field, old_bucket)
        total += _field_cost(_MARKS_FIELD, encoded_marks) - _field_cost(_MARKS_FIELD, old_marks)
        if total > MAX_WORKSPACE_BYTES:
            return False

        pipe.multi()
        if stale:
            pipe.hdel(key, *[name for name, _ in stale])
        pipe.hset(
            key,
            mapping={field: encoded_bucket, _MARKS_FIELD: encoded_marks, _BYTES_FIELD: total},
        )
        pipe.expire(key, KEY_TTL_SECONDS)
        pipe.execute()
        return True


def _text(raw: Any) -> str | None:
    if raw is None:
        return None
    return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)


_WINDOWS = (("last_15m", 15 * 60), ("last_1h", 60 * 60), ("last_24h", WINDOW_SECONDS))


def read_timings(
    workspace_id: uuid.UUID,
    *,
    include_series: bool = True,
    now: float | None = None,
) -> dict[str, Any] | None:
    """The rolling window summarized for 15 minutes, 1 hour and 24 hours.

    Returns None when nothing has been reported or Redis cannot be read; a
    missing cache is not an error for the caller.
    """

    timestamp = time.time() if now is None else now
    try:
        stored = cast(dict[Any, Any], redis_client.get_redis().hgetall(_key(workspace_id)))
    except Exception:  # noqa: BLE001 - a missing cache is not a tool failure
        logger.warning("Could not read app timings for %s", workspace_id, exc_info=True)
        return None
    buckets: list[tuple[int, dict[str, Any]]] = []
    marks: dict[str, list[int]] = {}
    for raw_name, raw_value in stored.items():
        name = _text(raw_name) or ""
        decoded = _decode(raw_value)
        if name == _MARKS_FIELD and isinstance(decoded, dict):
            marks = decoded
        elif name.startswith(_BUCKET_PREFIX) and isinstance(decoded, dict):
            try:
                buckets.append((int(name[len(_BUCKET_PREFIX) :]), decoded))
            except ValueError:
                continue
    if not buckets:
        return None
    buckets.sort(key=lambda entry: entry[0])
    windows = {
        label: summarize(
            [bucket for start, bucket in buckets if start + BUCKET_SECONDS > timestamp - seconds],
            marks,
        )
        for label, seconds in _WINDOWS
    }
    result: dict[str, Any] = {
        "bucket_seconds": BUCKET_SECONDS,
        "histogram_bounds_ms": list(HISTOGRAM_BOUNDS_MS),
        "windows": windows,
    }
    if include_series:
        result["series"] = [
            {
                "start": start,
                "requests": sum(r["count"] for r in bucket.get("routes", {}).values()),
                "errors": sum(r["errors"] for r in bucket.get("routes", {}).values()),
                "reports": bucket.get("reports", 0),
            }
            for start, bucket in buckets
        ]
    return result


__all__ = [
    "BUCKET_SECONDS",
    "MAX_WORKSPACE_BYTES",
    "read_timings",
    "store_timings",
]
