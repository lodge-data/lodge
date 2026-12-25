"""Revision-scoped, bounded Redis slices of complete cohort summaries."""

from __future__ import annotations

import logging
import uuid
import zlib
from collections.abc import Mapping
from typing import Any, cast

import redis

from backend.core.project_branches.namespace import branch_mutable_key
from backend.modules.ontology.timeseries import summary_redis_budget
from backend.modules.ontology.timeseries.summary_cache_storage import (
    SERVING_TTL_SECONDS,
    cache_client,
    decode_payload,
    encode_payload,
)
from backend.modules.ontology.timeseries.summary_partition_store import PartitionSet

logger = logging.getLogger(__name__)
_SKIP_SECONDS = 300


def _key(context: Any, suffix: str) -> str:
    return branch_mutable_key(context.prefix, f"cohort-slices:{suffix}")


def should_backfill(context: Any, client: redis.Redis | None = None) -> bool:
    try:
        client = client or cache_client()
        return not client.exists(_key(context, "skip")) and load(context, [], client=client) is None
    except redis.RedisError:
        return False


def publish(context: Any, dimension: str, payloads: Mapping[str, bytes]) -> bool:
    """Write the data before a complete manifest; failed writes cannot expose gaps."""
    if not context.open_inputs or not context.revision:
        return False
    try:
        client = cache_client()
        if not dimension or not payloads:
            client.set(_key(context, "skip"), "1", ex=_SKIP_SECONDS)
            return False
        if not should_backfill(context, client):
            return False
        token = uuid.uuid4().hex
        offsets: dict[str, list[int]] = {}
        size = 0
        ordered = sorted(payloads.items())
        for value, payload in ordered:
            offsets[value] = [size, len(payload)]
            size += len(payload)
        manifest = encode_payload(
            {"v": 1, "token": token, "dimension": dimension, "offsets": offsets}
        )
        if not summary_redis_budget.write(
            client,
            {
                _key(context, f"data:{token}"): b"".join(payload for _, payload in ordered),
                _key(context, "manifest"): manifest,
            },
            ttl=SERVING_TTL_SECONDS,
        ):
            client.set(_key(context, "skip"), "1", ex=_SKIP_SECONDS)
            return False
        return True
    except (redis.RedisError, TypeError, ValueError) as exc:
        logger.warning("Summary slice publication skipped: %s", exc)
        return False


def load(
    context: Any, values: list[str], *, client: redis.Redis | None = None
) -> PartitionSet | None:
    """Read named slices only, refusing an incomplete or malformed cache entry."""
    try:
        client = client or cache_client()
        raw = cast(bytes | None, client.get(_key(context, "manifest")))
        if raw is None:
            return None
        manifest = decode_payload(raw)
        if not isinstance(manifest, dict) or manifest.get("v") != 1:
            return None
        token, dimension, offsets = (
            manifest.get("token"),
            manifest.get("dimension"),
            manifest.get("offsets"),
        )
        if not isinstance(token, str) or len(token) != 32 or uuid.UUID(hex=token).hex != token:
            return None
        if not isinstance(dimension, str) or not dimension or not isinstance(offsets, dict):
            return None
        end = 0
        for key, entry in sorted(offsets.items()):
            if (
                not isinstance(key, str)
                or not isinstance(entry, list)
                or len(entry) != 2
                or type(entry[0]) is not int
                or type(entry[1]) is not int
                or entry[0] != end
                or entry[1] <= 0
            ):
                return None
            end += entry[1]
        data_key = _key(context, f"data:{token}")
        if not client.exists(data_key) or client.strlen(data_key) != end:
            return None
        selected = {value: offsets[value] for value in set(values) if value in offsets}
        pipeline = client.pipeline(transaction=False)
        for start, length in selected.values():
            pipeline.getrange(data_key, start, start + length - 1)
        results = pipeline.execute()
        if any(
            len(payload) != entry[1]
            for payload, entry in zip(results, selected.values(), strict=True)
        ):
            return None
        try:
            for payload in results:
                decoded = decode_payload(payload)
                if not isinstance(decoded, list) or any(
                    not isinstance(item, list) or len(item) != 3 for item in decoded
                ):
                    raise ValueError("Invalid summary slice")
        except (TypeError, ValueError, zlib.error, UnicodeDecodeError):
            _invalidate_manifest(client, context, raw)
            return None
        return PartitionSet(context.revision, dimension, dict(zip(selected, results, strict=True)))
    except (redis.RedisError, TypeError, ValueError, KeyError, OverflowError, zlib.error) as exc:
        logger.warning("Summary slice cache unavailable: %s", exc)
        return None


def _invalidate_manifest(client: redis.Redis, context: Any, original: bytes) -> None:
    """Remove only the corrupted generation; never remove a concurrent replacement."""
    key = _key(context, "manifest")
    try:
        with client.pipeline() as pipeline:
            pipeline.watch(key)
            if pipeline.get(key) == original:
                pipeline.multi()
                pipeline.delete(key)
                pipeline.execute()
    except redis.RedisError:
        logger.warning("Could not invalidate corrupt summary slices", exc_info=True)
