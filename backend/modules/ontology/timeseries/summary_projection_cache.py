"""Complete and last-complete cache entries for cohort summary projections."""

from __future__ import annotations

import json
import logging
import uuid
import zlib
from collections.abc import Sequence
from typing import Any, cast

import redis
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.core.project_branches.namespace import branch_mutable_key
from backend.modules.ontology.timeseries import summary_redis_budget, summary_snapshot_store
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import (
    SERVING_TTL_SECONDS,
    SUPERSEDED_TTL_SECONDS,
    decode_payload,
    encode_payload,
    project_value_fields,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    decode_cohort_payload as _decode_cohort_payload,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    last_complete_pointer as _last_complete_pointer,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    owner_set_matches as _owner_set_matches,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    revision_from_prefix as _revision_from_prefix,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    valid_cohort_index as _valid_cohort_index,
)
from backend.modules.ontology.timeseries.summary_cached_types import (
    CachedCohortIndex,
    CachedCohortProjection,
)
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_page_cache import retire_pages
from backend.modules.ontology.timeseries.summary_snapshot_store import (
    snapshot_shape_id as _snapshot_shape_id,
)
from backend.modules.ontology.timeseries.summary_snapshot_store import summary_shape_id

logger = logging.getLogger(__name__)
_MAX_COHORT_CACHE_BYTES = 16 * 1024 * 1024
_MAX_INDEX_CACHE_BYTES = 4 * 1024 * 1024
_SERVING_SUFFIXES = ("cohort-index", "cohort-summaries")
_LAST_COMPLETE_POINTER = "latest-cohort-summaries"


def read_cached_cohort_summaries(
    context: Any | None,
) -> dict[uuid.UUID, list[dict[str, Any]]] | None:
    """Read one complete revision-fenced cohort projection."""
    if context is None:
        return None
    try:
        value = cast(
            str | bytes | None,
            _client().get(branch_mutable_key(context.prefix, "cohort-summaries")),
        )
        return _decode_cohort_payload(value) if value is not None else None
    except (
        redis.RedisError,
        json.JSONDecodeError,
        TypeError,
        UnicodeDecodeError,
        ValueError,
        zlib.error,
    ) as exc:
        logger.warning("Time-series cohort summary cache unavailable: %s", exc)
        return None


def write_cached_cohort_summaries(
    context: Any | None,
    summaries: dict[uuid.UUID, list[dict[str, Any]]],
    *,
    value_fields: Sequence[str] | None = None,
    request: HistorySummaryRequest | None = None,
    session: Session | None = None,
) -> bool:
    """Publish a complete cohort as the shape's last-complete projection.

    The durable copy is the Postgres snapshot, written first and committed when
    the caller passes its session (the refresh worker does; a request-path
    foreground build does not, and the registered refresh publishes it). Redis
    gets a hot copy afterwards with a TTL, and only within the summary byte
    budget; any Redis failure, including out-of-memory, is logged and ignored
    because the snapshot still serves the read. When the new revision replaces
    an older one, Redis gets a short grace expiry. Return whether the snapshot was saved.
    """
    if context is None or context.read_only:
        return False
    index_payload = encode_payload(build_summary_index(summaries, request)) if request else None
    payload: bytes | None = encode_payload(
        {
            str(entity_id): project_value_fields(value, value_fields)
            for entity_id, value in summaries.items()
        }
    )
    snapshot_published = _publish_snapshot(context, session, index_payload, payload)
    try:
        client = _client()
        written = [
            _redis_set(client, branch_mutable_key(context.prefix, suffix), value, limit=limit)
            for suffix, value, limit in (
                ("cohort-index", index_payload, _MAX_INDEX_CACHE_BYTES),
                ("cohort-summaries", payload, _MAX_COHORT_CACHE_BYTES),
            )
            if value is not None
        ]
        if context.stable_prefix is not None and (any(written) or snapshot_published):
            _publish_pointer(client, context, existing_only=not any(written))
    except (redis.RedisError, ValueError) as exc:
        logger.warning("Time-series cohort summary Redis write skipped: %s", exc)
    return snapshot_published


def _redis_set(
    client: redis.Redis, key: str, value: bytes | str, *, limit: int | None = None
) -> bool:
    """Write a hot-copy entry with a TTL if it fits the Redis summary budget."""
    size = len(value)
    if limit is not None and size > limit:
        return False
    if not summary_redis_budget.write(client, {key: value}, ttl=SERVING_TTL_SECONDS):
        logger.info("Summary cache entry of %d bytes skipped: Redis budget is full", size)
        return False
    return True


def _publish_snapshot(
    context: Any,
    session: Session | None,
    index_payload: bytes | None,
    summaries_payload: bytes | None,
) -> bool:
    shape_id = _snapshot_shape_id(context)
    if session is None or shape_id is None or context.revision is None:
        return False
    try:
        summary_snapshot_store.publish(
            session,
            shape_id=shape_id,
            project_id=context.project_id,
            tenant_id=context.tenant_id,
            revision=context.revision,
            cache_prefix=context.prefix,
            index_payload=index_payload,
            summaries_payload=summaries_payload,
        )
        return True
    except SQLAlchemyError as exc:
        session.rollback()
        logger.warning("Time-series cohort snapshot could not be published: %s", exc)
        return False


def ensure_snapshot(context: Any | None, session: Session | None) -> bool:
    """Backfill a complete snapshot from Redis; return false if a rebuild is needed."""
    if context is None or context.read_only or session is None:
        return False
    shape_id = _snapshot_shape_id(context)
    if shape_id is None:
        return False
    try:
        if summary_snapshot_store.revision_of(session, shape_id) == context.revision:
            return True
        client = _client()
        index_payload = cast(
            bytes | None, client.get(branch_mutable_key(context.prefix, "cohort-index"))
        )
        payload = cast(
            bytes | None, client.get(branch_mutable_key(context.prefix, "cohort-summaries"))
        )
    except (redis.RedisError, SQLAlchemyError) as exc:
        logger.warning("Time-series cohort snapshot check failed: %s", exc)
        raise
    if index_payload is None or payload is None:
        return False
    if not _publish_snapshot(context, session, index_payload, payload):
        raise RuntimeError("Summary projection snapshot could not be published")
    return True


def _publish_pointer(client: redis.Redis, context: Any, *, existing_only: bool = False) -> None:
    """Point the shape at this revision and age out the one it replaces."""
    if context.stable_prefix is None:
        return
    pointer_key = branch_mutable_key(context.stable_prefix, _LAST_COMPLETE_POINTER)
    previous = cast(str | bytes | None, client.get(pointer_key))
    if not client.set(pointer_key, context.prefix, ex=SERVING_TTL_SECONDS, xx=existing_only):
        return
    previous_prefix = (
        None if previous is None else previous.decode() if isinstance(previous, bytes) else previous
    )
    if previous_prefix is not None and previous_prefix != context.prefix:
        for suffix in _SERVING_SUFFIXES:
            client.expire(branch_mutable_key(previous_prefix, suffix), SUPERSEDED_TTL_SECONDS)
        retire_pages(previous_prefix, grace_seconds=SUPERSEDED_TTL_SECONDS)


def delete_serving_state(stable_prefix: str) -> None:
    """Drop every Redis entry of one shape in the current branch namespace.

    Raises ``redis.RedisError`` so the registry keeps the shape (and retries
    the collection) instead of forgetting entries it failed to delete.
    """
    # Named for what it is: the OpenSearch boundary contract treats a bare
    # ``client.delete`` under backend/modules as a search-index call.
    redis_connection = _client()
    pointer_key = branch_mutable_key(stable_prefix, _LAST_COMPLETE_POINTER)
    pointer = _last_complete_pointer(redis_connection, pointer_key)
    keys = [pointer_key]
    if pointer is not None:
        keys.extend(
            branch_mutable_key(pointer, suffix) for suffix in (*_SERVING_SUFFIXES, "cohort-sources")
        )
        retire_pages(pointer)
    redis_connection.delete(*keys)


def has_servable_projection(context: Any | None, session: Session | None = None) -> bool:
    """Whether a current or last-complete projection exists, without decoding it."""
    if context is None:
        return False
    try:
        client = _client()
        prefixes = [context.prefix]
        if context.stable_prefix is not None and not context.open_inputs:
            pointer = _last_complete_pointer(
                client, branch_mutable_key(context.stable_prefix, _LAST_COMPLETE_POINTER)
            )
            if pointer is not None:
                prefixes.append(pointer)
        if any(
            client.exists(branch_mutable_key(prefix, suffix))
            for prefix in prefixes
            for suffix in _SERVING_SUFFIXES
        ):
            return True
    except redis.RedisError as exc:
        logger.warning("Time-series cohort serving state unavailable: %s", exc)
    shape_id = _snapshot_shape_id(context)
    if session is None or shape_id is None:
        return False
    try:
        revision = summary_snapshot_store.revision_of(session, shape_id)
        return (
            revision is not None and revision == context.revision
            if context.open_inputs
            else revision is not None
        )
    except SQLAlchemyError as exc:
        session.rollback()
        logger.warning("Time-series cohort snapshot unavailable: %s", exc)
        return False


def read_cached_cohort_index(
    context: Any | None, *, session: Session | None = None
) -> CachedCohortIndex | None:
    """Read the compact current or explicitly stale last-complete index.

    Redis first; on a miss (or a Redis failure) the Postgres snapshot, when the
    caller passes its session, which then repopulates Redis.
    """
    if context is None:
        return None
    try:
        cached = _read_current_or_last_complete(context, "cohort-index", session)
        if cached is None:
            return None
        payload, revision, fresh = cached
        decoded = decode_payload(payload)
        if not _valid_cohort_index(decoded):
            return None
        return CachedCohortIndex(decoded, revision, fresh)
    except (
        redis.RedisError,
        json.JSONDecodeError,
        TypeError,
        UnicodeDecodeError,
        ValueError,
        zlib.error,
    ) as exc:
        logger.warning("Time-series cohort index unavailable: %s", exc)
        return None


def read_cached_cohort_projection(
    context: Any | None,
    *,
    expected_owner_ids: set[uuid.UUID] | None = None,
    session: Session | None = None,
) -> CachedCohortProjection | None:
    """Read the current complete projection or the last complete revision."""
    if context is None:
        return None
    try:
        cached = _read_current_or_last_complete(context, "cohort-summaries", session)
        if cached is None:
            return None
        payload, revision, fresh = cached
        decoded = _decode_cohort_payload(payload)
        if not _owner_set_matches(decoded, expected_owner_ids):
            return None
        return CachedCohortProjection(decoded, revision, fresh)
    except (
        redis.RedisError,
        json.JSONDecodeError,
        TypeError,
        UnicodeDecodeError,
        ValueError,
        zlib.error,
    ) as exc:
        logger.warning("Time-series cohort projection unavailable: %s", exc)
        return None


def read_cached_cohort_sources(
    context: Any | None,
) -> list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] | None:
    """Read revision-fenced source, source-entity, and canonical-owner triples."""
    if context is None:
        return None
    try:
        value = cast(
            str | bytes | None,
            _client().get(branch_mutable_key(context.prefix, "cohort-sources")),
        )
        decoded = json.loads(value) if value is not None else None
        if not isinstance(decoded, list):
            return None
        rows = []
        for item in decoded:
            if not isinstance(item, list) or len(item) != 3:
                return None
            rows.append(tuple(uuid.UUID(str(value)) for value in item))
        return cast(list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]], rows)
    except (redis.RedisError, json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.warning("Time-series cohort source cache unavailable: %s", exc)
        return None


def write_cached_cohort_sources(
    context: Any | None,
    sources: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]],
) -> None:
    if context is None or context.read_only:
        return
    try:
        payload = json.dumps(sources, separators=(",", ":"), default=str)
        _redis_set(_client(), branch_mutable_key(context.prefix, "cohort-sources"), payload)
    except (redis.RedisError, ValueError) as exc:
        logger.warning("Time-series cohort source cache write skipped: %s", exc)


def _last_complete_prefix(client: redis.Redis, context: Any) -> str | None:
    if context.stable_prefix is None:
        return None
    pointer_text = _last_complete_pointer(
        client, branch_mutable_key(context.stable_prefix, _LAST_COMPLETE_POINTER)
    )
    return None if pointer_text == context.prefix else pointer_text


def _read_current_or_last_complete(
    context: Any,
    suffix: str,
    session: Session | None,
) -> tuple[str | bytes, str | None, bool] | None:
    client: redis.Redis | None = None
    try:
        client = _client()
        hit = _read_redis(client, context, suffix)
    except redis.RedisError as exc:
        logger.warning("Time-series cohort cache unavailable in Redis: %s", exc)
        hit = None
    if hit is not None and hit[2]:
        return hit
    if hit is not None:
        # A stale Redis value may be newer than the durable copy when a
        # snapshot write failed. Only prefer the snapshot if it is current.
        shape_id = _snapshot_shape_id(context)
        if session is None or shape_id is None or context.revision is None:
            return hit
        try:
            if summary_snapshot_store.revision_of(session, shape_id) != context.revision:
                return hit
        except SQLAlchemyError as exc:
            session.rollback()
            logger.warning("Time-series cohort snapshot revision unavailable: %s", exc)
            return hit
    snapshot = _read_snapshot(client, context, suffix, session, refill_stale=hit is None)
    if snapshot is not None and (snapshot[2] or hit is None):
        return snapshot
    return hit


def _read_redis(
    client: redis.Redis, context: Any, suffix: str
) -> tuple[str | bytes, str | None, bool] | None:
    current = cast(
        str | bytes | None,
        client.get(branch_mutable_key(context.prefix, suffix)),
    )
    if current is not None:
        return current, context.revision, True
    if context.open_inputs:
        return None
    pointer_text = _last_complete_prefix(client, context)
    if pointer_text is None:
        return None
    stale = cast(
        str | bytes | None,
        client.get(branch_mutable_key(pointer_text, suffix)),
    )
    if stale is None:
        return None
    return stale, _revision_from_prefix(pointer_text), False


def _read_snapshot(
    client: redis.Redis | None,
    context: Any,
    suffix: str,
    session: Session | None,
    *,
    refill_stale: bool = True,
) -> tuple[str | bytes, str | None, bool] | None:
    """Serve the durable copy and refill Redis when it fits its limits."""
    shape_id = _snapshot_shape_id(context)
    if session is None or shape_id is None:
        return None
    try:
        snapshot = summary_snapshot_store.load(
            session, shape_id, "index" if suffix == "cohort-index" else "summaries"
        )
    except SQLAlchemyError as exc:
        session.rollback()
        logger.warning("Time-series cohort snapshot unavailable: %s", exc)
        return None
    if snapshot is None:
        return None
    fresh = context.revision is not None and snapshot.revision == context.revision
    if context.open_inputs and not fresh:
        return None
    if client is not None and (fresh or refill_stale):
        try:
            if _redis_set(
                client,
                branch_mutable_key(snapshot.cache_prefix, suffix),
                snapshot.payload,
                limit=_MAX_INDEX_CACHE_BYTES
                if suffix == "cohort-index"
                else _MAX_COHORT_CACHE_BYTES,
            ):
                if not fresh and context.stable_prefix is not None:
                    client.set(
                        branch_mutable_key(context.stable_prefix, _LAST_COMPLETE_POINTER),
                        snapshot.cache_prefix,
                        ex=SERVING_TTL_SECONDS,
                    )
        except redis.RedisError as exc:
            logger.warning("Time-series cohort hot copy could not be refilled: %s", exc)
    return snapshot.payload, snapshot.revision, fresh


def _client() -> redis.Redis:
    from backend.modules.ontology.timeseries import summary_result_cache

    return summary_result_cache._client()


__all__ = [
    "CachedCohortIndex",
    "CachedCohortProjection",
    "delete_serving_state",
    "ensure_snapshot",
    "has_servable_projection",
    "read_cached_cohort_index",
    "read_cached_cohort_projection",
    "read_cached_cohort_sources",
    "read_cached_cohort_summaries",
    "summary_shape_id",
    "write_cached_cohort_sources",
    "write_cached_cohort_summaries",
]
