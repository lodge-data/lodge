"""Revision-scoped pages of a complete cohort summary in the Redis hot cache."""

from __future__ import annotations

import logging
import uuid
import zlib
from dataclasses import dataclass
from typing import Any, cast

import redis

from backend.core.project_branches.namespace import branch_mutable_key
from backend.core.utils.gc_pause import gc_paused
from backend.modules.ontology.timeseries import summary_redis_budget
from backend.modules.ontology.timeseries.summary_cache_storage import (
    SERVING_TTL_SECONDS,
    cache_client,
    decode_cohort_payload,
    decode_payload,
    encode_payload,
    project_value_fields,
)

logger = logging.getLogger(__name__)
_PAGE_SIZE = 256
_SKIP_SECONDS = 300
_LOCK_SECONDS = 300


@dataclass(frozen=True)
class CohortPages:
    owners: list[uuid.UUID]
    offsets: list[tuple[int, int]]
    data_key: str


def _key(context: Any, suffix: str) -> str:
    return branch_mutable_key(context.prefix, suffix)


def _client() -> redis.Redis:
    return cache_client()


def read_manifest(context: Any | None) -> CohortPages | None:
    """Return complete current-revision membership, or fall back to the snapshot."""
    if context is None or context.read_only or context.revision is None:
        return None
    try:
        client = _client()
        raw = client.get(_key(context, "cohort-pages"))
        if raw is None:
            return None
        data = decode_payload(cast(bytes, raw))
        if not isinstance(data, dict) or data.get("v") != 1:
            return None
        token = data.get("token")
        if not isinstance(token, str) or len(token) != 32 or uuid.UUID(hex=token).hex != token:
            return None
        raw_owners, raw_offsets = data.get("owners"), data.get("offsets")
        if not isinstance(raw_owners, list) or not isinstance(raw_offsets, list):
            return None
        if any(not isinstance(value, str) for value in raw_owners):
            return None
        owners = [uuid.UUID(value) for value in raw_owners]
        if owners != sorted(set(owners), key=str):
            return None
        if len(raw_offsets) != (len(owners) + _PAGE_SIZE - 1) // _PAGE_SIZE:
            return None
        offsets: list[tuple[int, int]] = []
        end = 0
        for entry in raw_offsets:
            if (
                not isinstance(entry, list)
                or len(entry) != 2
                or type(entry[0]) is not int
                or type(entry[1]) is not int
                or entry[0] != end
                or entry[1] <= 0
            ):
                return None
            offsets.append((entry[0], entry[1]))
            end += entry[1]
        data_key = _key(context, f"cohort-pages-data:{token}")
        if not client.exists(data_key) or client.strlen(data_key) != end:
            return None
        return CohortPages(owners, offsets, data_key)
    except (redis.RedisError, TypeError, ValueError, KeyError, OverflowError, zlib.error) as exc:
        logger.warning("Summary page manifest unavailable: %s", exc)
        return None


def read_pages(
    pages: CohortPages, owner_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict]] | None:
    """Read only pages containing the already-governed owners; fail closed on gaps."""
    if not owner_ids:
        return {}
    positions = {owner: index for index, owner in enumerate(pages.owners)}
    if any(owner not in positions for owner in owner_ids):
        return None
    page_numbers = sorted({positions[owner] // _PAGE_SIZE for owner in owner_ids})
    try:
        pipeline = _client().pipeline(transaction=False)
        for number in page_numbers:
            start, length = pages.offsets[number]
            pipeline.getrange(pages.data_key, start, start + length - 1)
        payloads = pipeline.execute()
        # The decoded pages are acyclic. Keep collection paused across their
        # assembly so every chunk does not rescan all earlier chunks.
        with gc_paused():
            result: dict[uuid.UUID, list[dict]] = {}
            for number, payload in zip(page_numbers, payloads, strict=True):
                _, length = pages.offsets[number]
                if len(payload) != length:
                    return None
                decoded = decode_cohort_payload(payload)
                expected = set(pages.owners[number * _PAGE_SIZE : (number + 1) * _PAGE_SIZE])
                if set(decoded) != expected:
                    return None
                result.update(decoded)
            return {owner: result[owner] for owner in owner_ids}
    except (redis.RedisError, TypeError, ValueError, KeyError, IndexError, zlib.error) as exc:
        logger.warning("Summary pages unavailable: %s", exc)
        return None


def publish_pages(
    context: Any | None,
    summaries: dict[uuid.UUID, list[dict[str, Any]]],
    *,
    value_fields: list[str] | None = None,
) -> bool:
    """Publish all pages before their manifest, within the shared Redis budget."""
    if context is None or context.read_only or context.revision is None:
        return False
    client: redis.Redis | None = None
    lock_key = _key(context, "cohort-pages-lock")
    token = uuid.uuid4().hex
    locked = False
    try:
        client = _client()
        locked = bool(client.set(lock_key, token, nx=True, ex=_LOCK_SECONDS))
        if not locked:
            return False
        if read_manifest(context) is not None:
            return True
        owners = sorted(summaries, key=str)
        if len(owners) <= _PAGE_SIZE:
            # A single small payload is already cheap to decode. Do not spend
            # broker-shared Redis capacity duplicating it.
            client.set(_key(context, "cohort-pages-skip"), "1", ex=SERVING_TTL_SECONDS)
            return False
        offsets: list[tuple[int, int]] = []
        blob = bytearray()
        for start in range(0, len(owners), _PAGE_SIZE):
            chunk = {
                str(owner): project_value_fields(summaries[owner], value_fields)
                for owner in owners[start : start + _PAGE_SIZE]
            }
            payload = encode_payload(chunk)
            offsets.append((len(blob), len(payload)))
            blob.extend(payload)
        manifest = encode_payload(
            {
                "v": 1,
                "token": token,
                "owners": [str(owner) for owner in owners],
                "offsets": offsets,
            }
        )
        data_key = _key(context, f"cohort-pages-data:{token}")
        if not summary_redis_budget.write(
            client,
            {data_key: bytes(blob), _key(context, "cohort-pages"): manifest},
            ttl=SERVING_TTL_SECONDS,
        ):
            client.set(_key(context, "cohort-pages-skip"), "1", ex=_SKIP_SECONDS)
            return False
        return True
    except (redis.RedisError, TypeError, ValueError) as exc:
        logger.warning("Summary page publication skipped: %s", exc)
        return False
    finally:
        if locked and client is not None:
            try:
                client.eval(
                    "if redis.call('get', KEYS[1]) == ARGV[1] "
                    "then return redis.call('del', KEYS[1]) else return 0 end",
                    1,
                    lock_key,
                    token,
                )
            except redis.RedisError:
                logger.warning("Summary page lock cleanup failed", exc_info=True)


def should_backfill(context: Any | None) -> bool:
    if context is None or context.read_only or context.revision is None:
        return False
    try:
        if _client().exists(_key(context, "cohort-pages-skip")):
            return False
        return read_manifest(context) is None
    except redis.RedisError:
        return False


def ensure_pages(context: Any, session: Any) -> None:
    """Backfill from a verified complete snapshot without recomputing its sources."""
    if not should_backfill(context):
        return
    from backend.modules.ontology.timeseries.summary_projection_cache import (
        read_cached_cohort_projection,
    )

    complete = read_cached_cohort_projection(context, session=session)
    if complete is not None and complete.fresh:
        publish_pages(context, complete.summaries)


def retire_pages(prefix: str, *, grace_seconds: int | None = None) -> None:
    """Expire superseded pages or delete the pages of a collected shape."""
    try:
        client = _client()
        manifest_key = branch_mutable_key(prefix, "cohort-pages")
        raw = client.get(manifest_key)
        keys = [manifest_key, branch_mutable_key(prefix, "cohort-pages-skip")]
        if raw is not None:
            data = decode_payload(cast(bytes, raw))
            token = data.get("token") if isinstance(data, dict) else None
            if isinstance(token, str) and len(token) == 32 and uuid.UUID(hex=token).hex == token:
                keys.append(branch_mutable_key(prefix, f"cohort-pages-data:{token}"))
        if grace_seconds is None:
            client.delete(*keys)
        else:
            pipeline = client.pipeline(transaction=False)
            for key in keys:
                pipeline.expire(key, grace_seconds)
            pipeline.execute()
    except (redis.RedisError, TypeError, ValueError, zlib.error) as exc:
        logger.warning("Summary page retirement skipped: %s", exc)
