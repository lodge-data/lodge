"""Small shared Redis codec for time-series summary caches."""

from __future__ import annotations

import json
import uuid
import zlib
from collections.abc import Sequence
from functools import lru_cache
from typing import Any, cast

import redis
from pydantic_core import from_json

from backend.config import settings
from backend.core.utils.gc_pause import gc_paused

# Ordinary cache entries (per-entity summaries, discovered sources).
TTL_SECONDS = 7 * 86_400
# Redis hot copy of a shape's serving state. The durable copy is the Postgres
# snapshot, which refills Redis on a miss, so this is only a latency cache.
SERVING_TTL_SECONDS = 24 * 3_600
# Grace period for a serving entry that a newer revision has replaced.
SUPERSEDED_TTL_SECONDS = 3_600
COMPRESSED_PREFIX = b"\x00LZ1"


@lru_cache(maxsize=1)
def cache_client() -> redis.Redis:
    """Reuse the thread-safe connection pool across summary-cache operations."""
    return redis.Redis.from_url(
        settings.redis_url,
        decode_responses=False,
        socket_connect_timeout=0.2,
        socket_timeout=0.5,
    )


def encode_payload(value: Any) -> bytes:
    raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    return COMPRESSED_PREFIX + zlib.compress(raw, level=6)


def decode_payload(value: str | bytes) -> Any:
    with gc_paused():
        if isinstance(value, bytes):
            if value.startswith(COMPRESSED_PREFIX):
                return json.loads(zlib.decompress(value[len(COMPRESSED_PREFIX) :]))
            value = value.decode()
        return json.loads(value)


def project_value_fields(
    summaries: list[dict[str, Any]], value_fields: Sequence[str] | None
) -> list[dict[str, Any]]:
    if value_fields is None:
        return summaries
    fields = list(dict.fromkeys(value_fields))
    return [
        {
            **summary,
            "values": {
                name: {field: stats.get(field) for field in fields}
                for name, stats in (summary.get("values") or {}).items()
                if isinstance(stats, dict)
            },
        }
        for summary in summaries
    ]


def revision_from_prefix(prefix: str) -> str | None:
    return prefix.rsplit(":", 2)[-2] if ":" in prefix else None


def valid_cohort_index(value: Any) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("owners"), dict):
        return False
    try:
        return all(uuid.UUID(str(owner_id)) for owner_id in value["owners"])
    except (TypeError, ValueError):
        return False


def decode_cohort_payload(value: str | bytes) -> dict[uuid.UUID, list[dict[str, Any]]]:
    # Millions of acyclic objects are created here; see gc_pause for the cost
    # of letting the cycle collector rescan them while they are built.
    with gc_paused():
        if isinstance(value, bytes) and value.startswith(COMPRESSED_PREFIX):
            raw = zlib.decompress(value[len(COMPRESSED_PREFIX) :])
            try:
                decoded = from_json(raw)
            except ValueError:
                # The standard decoder accepts lone surrogate escapes, which
                # can occur in existing JSON even though they are not Unicode.
                decoded = json.loads(raw)
        else:
            decoded = decode_payload(value)
        if not isinstance(decoded, dict):
            raise ValueError("cohort projection must be an object")
        result: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for raw_id, summaries in decoded.items():
            if not isinstance(summaries, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("values"), dict)
                for item in summaries
            ):
                raise ValueError("cohort projection has an invalid summary shape")
            result[uuid.UUID(str(raw_id))] = summaries
        return result


def owner_set_matches(
    summaries: dict[uuid.UUID, list[dict[str, Any]]], expected: set[uuid.UUID] | None
) -> bool:
    return expected is None or set(summaries) == expected


def last_complete_pointer(client: redis.Redis, pointer_key: str) -> str | None:
    pointer = cast(str | bytes | None, client.get(pointer_key))
    if pointer is None:
        return None
    return pointer.decode() if isinstance(pointer, bytes) else str(pointer)


__all__ = [
    "SERVING_TTL_SECONDS",
    "SUPERSEDED_TTL_SECONDS",
    "TTL_SECONDS",
    "cache_client",
    "decode_payload",
    "encode_payload",
    "project_value_fields",
]
