"""Bounded current-only cache for an already-admitted restricted projection."""

from __future__ import annotations

import json
import logging
import zlib
from typing import Any, cast

import redis

from backend.modules.ontology.timeseries import summary_redis_budget
from backend.modules.ontology.timeseries.summary_cache_storage import (
    cache_client,
    decode_payload,
    encode_payload,
    valid_cohort_index,
)

logger = logging.getLogger(__name__)
_MAX_BYTES = 4 * 1024 * 1024
_TTL_SECONDS = 600


def _key(revision: str) -> str:
    return f"{summary_redis_budget.KEY_PREFIX}restricted-index:{revision}"


def read_index(revision: str) -> dict[str, Any] | None:
    try:
        payload = cast(str | bytes | None, cache_client().get(_key(revision)))
        if payload is None:
            return None
        value = decode_payload(payload)
        return value if valid_cohort_index(value) else None
    except (
        redis.RedisError,
        ValueError,
        TypeError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        zlib.error,
    ):
        logger.warning("Restricted summary cache read failed", exc_info=True)
        return None


def write_index(revision: str, index: dict[str, Any]) -> None:
    try:
        payload = encode_payload(index)
        if len(payload) > _MAX_BYTES:
            return
        client = cache_client()
        summary_redis_budget.write(client, {_key(revision): payload}, ttl=_TTL_SECONDS)
    except (redis.RedisError, ValueError, TypeError):
        logger.warning("Restricted summary cache write failed", exc_info=True)
