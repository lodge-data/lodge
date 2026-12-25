"""Generic lifecycle for revision-keyed cohort summary projections.

Shapes are registered by the existing cohort read path.  A worker refreshes
registered shapes after their source revision changes; callers continue to use
the existing batch API and can serve the last complete revision while a new
one is being built.

Serving contract.  A registered shape's last-complete projection is durable
in Postgres (``summary_projection_snapshots``, one row per shape, replaced on
publish). Redis holds a hot copy with a TTL. It can reclaim idle pages before
skipping writes that exceed ``ontology_summary_redis_budget_bytes`` because
Redis is small, shared with the job broker and ``noeviction``.  A
read that misses Redis falls back to the snapshot and refills Redis, so a shape
that was ever built is never cold however long ago that was.  Storage stays
bounded because the registry owns the lifecycle: a shape that has not been read
for ``ontology_summary_idle_shape_days`` or whose project branch is no longer
active is collected with its snapshot, snapshots no registry entry names are
collected once old, and the registry itself is capped.  The periodic sweep also
detects source-revision changes; a change is rebuilt once it has been stable
for ``ontology_summary_refresh_debounce_seconds`` so a long data build does not
trigger a rebuild per commit.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from typing import Any, cast

import redis
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.config import settings
from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.core.project_branches.namespace import branch_mutable_key
from backend.core.project_branches.runtime import project_branch_is_active
from backend.modules.ontology.timeseries import summary_redis_budget, summary_snapshot_store
from backend.modules.ontology.timeseries.cohort import (
    COHORT_QUERY_CHUNK_SIZE,
    discover_cached_cohort_sources,
    summarize_cached_cohort,
    validate_cohort_group_filters,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import cache_client
from backend.modules.ontology.timeseries.summary_descriptor import (
    build_descriptor,
    cache_context_for_descriptor,
    optional_uuid,
    parse_descriptor,
    required_uuid,
    shape_description,
)
from backend.modules.ontology.timeseries.summary_page_cache import ensure_pages, publish_pages
from backend.modules.ontology.timeseries.summary_projection_cache import (
    delete_serving_state,
    ensure_snapshot,
    summary_shape_id,
)
from backend.modules.ontology.timeseries.summary_publication_guard import publication_guard
from backend.modules.ontology.timeseries.summary_refresh_queue import (
    enqueue_summary_refresh,
)
from backend.modules.ontology.timeseries.summary_refresh_queue import (
    promotion_key as _promotion_key,
)
from backend.modules.ontology.timeseries.summary_refresh_queue import (
    queue_key as _queue_key,
)
from backend.modules.ontology.timeseries.summary_refresh_state import (
    clear_failure,
    due_shapes,
    record_failure,
    record_verified,
    revision_has_settled,
    state_keys,
)
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    read_cached_cohort_index,
    read_cached_cohort_projection,
    summary_cache_context,
    write_cached_cohort_summaries,
)
from backend.modules.ontology.timeseries.summary_slices import ensure_slices, publish_slices
from backend.modules.ontology.timeseries.summary_subset_index import (
    REGISTRY_PREFIX,
    index_shape,
    unindex_shape,
)
from backend.modules.ontology.timeseries.summary_subset_proof import (
    discover_all_sources,
    ensure_requested_proof,
    record_proof,
)
from backend.modules.ontology.timeseries.summary_worker_lease import SummaryWorkerLease

logger = logging.getLogger(__name__)

_REGISTRY_PREFIX = REGISTRY_PREFIX
_REGISTRY_INDEX = f"{_REGISTRY_PREFIX}:index"
# Last time a read named the shape. Distinct from the index score, which is the
# last time a refresh was queued and orders the sweep.
_LAST_READ_INDEX = f"{_REGISTRY_PREFIX}:last-read"
# Descriptors are tiny and expire with the idle window; the durable serving
# state is the Postgres snapshot, not anything stored under this TTL.
_REGISTRY_TTL_SECONDS = 30 * 86_400
# Keep queued messages compatible with older workers during rolling releases.
# New workers shorten and renew this once they have actually started the job.
_QUEUE_TTL_SECONDS = 65 * 60
_MAX_REGISTERED_SHAPES = 1024
# A pass inspects every registered shape within one tick or two; a shape whose
# revision is unchanged is skipped without a job, so a larger pass stays cheap.
_MAX_REFRESH_SHAPES_PER_TICK = 256
_PRUNE_MISSING = """
if redis.call('exists', KEYS[1]) == 0 then
  redis.call('zrem', KEYS[2], ARGV[1])
  redis.call('zrem', KEYS[3], ARGV[1])
end
"""


def register_summary_shape(
    context: SummaryCacheContext | None,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    property_names: list[str],
    request: HistorySummaryRequest,
    group_filters: dict[str, list[str]],
    shape_dimensions: dict[str, Any],
    current_serving_state: bool = False,
) -> None:
    """Register a bounded declarative shape for asynchronous refresh.

    Registration is best effort and never participates in the request's
    result.  The context's shape hash is the stable identity; the current
    source revision remains in the cache key, so stale entries cannot satisfy
    a fresh request.
    """

    if context is None or context.stable_prefix is None:
        return
    shape_id = summary_shape_id(context.stable_prefix, branch_id)
    from backend.modules.ontology.timeseries.summary_read_activity import note_shape

    note_shape(shape_id)
    descriptor = build_descriptor(
        shape_id=shape_id,
        stable_prefix=context.stable_prefix,
        tenant_id=tenant_id,
        project_id=project_id,
        branch_id=branch_id,
        open_inputs=context.open_inputs,
        property_names=property_names,
        request=request,
        group_filters=group_filters,
        shape_dimensions=shape_dimensions,
    )
    try:
        client = _client()
        key = _descriptor_key(shape_id)
        payload = json.dumps(descriptor, separators=(",", ":"))
        pipeline = client.pipeline(transaction=False)
        now = time.time_ns() / 1_000_000_000
        pipeline.set(key, payload, ex=_REGISTRY_TTL_SECONDS)
        pipeline.zadd(_REGISTRY_INDEX, {shape_id: now}, nx=True)
        pipeline.zadd(_LAST_READ_INDEX, {shape_id: now})
        pipeline.zcard(_LAST_READ_INDEX)
        pipeline.get(state_keys(shape_id)[0])
        *_, registered, verified = pipeline.execute()
        if registered > _MAX_REGISTERED_SHAPES:
            _forget_least_recently_read(registered - _MAX_REGISTERED_SHAPES)
        index_shape(
            client,
            shape_id,
            shape_description(parse_descriptor(descriptor)),
            ttl_seconds=_REGISTRY_TTL_SECONDS,
        )
        if (
            not current_serving_state
            or context.revision is None
            or verified is None
            or _text_value(verified) != context.revision
        ):
            queue_summary_shape_refresh(descriptor)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError, redis.RedisError) as exc:
        logger.warning("Summary projection shape registration skipped: %s", exc)


def registered_summary_shapes(limit: int = _MAX_REFRESH_SHAPES_PER_TICK) -> list[dict[str, Any]]:
    """Return a bounded snapshot of registered shape descriptors."""

    try:
        client = _client()
        shape_ids = cast(list[Any], client.zrange(_REGISTRY_INDEX, 0, max(0, limit - 1)))
        values = cast(
            list[Any],
            client.mget([_descriptor_key(_text_value(shape_id)) for shape_id in shape_ids]),
        )
    except redis.RedisError as exc:
        logger.warning("Summary projection registry unavailable: %s", exc)
        return []
    descriptors: list[dict[str, Any]] = []
    missing: list[str] = []
    for shape_id, value in zip(shape_ids, values, strict=False):
        if value is None:
            missing.append(_text_value(shape_id))
            continue
        try:
            decoded = json.loads(_text_value(value))
            if isinstance(decoded, dict):
                decoded.setdefault("_shape_id", _text_value(shape_id))
                descriptors.append(decoded)
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            continue
    if missing:
        try:
            pipeline = client.pipeline(transaction=False)
            for shape_id in missing:
                pipeline.eval(
                    _PRUNE_MISSING,
                    3,
                    _descriptor_key(shape_id),
                    _REGISTRY_INDEX,
                    _LAST_READ_INDEX,
                    shape_id,
                )
            pipeline.execute()
        except redis.RedisError as exc:
            logger.warning("Summary projection registry cleanup failed (%s)", type(exc).__name__)
    return descriptors


def queue_summary_shape_refresh(descriptor: dict[str, Any]) -> bool:
    """Coalesce refreshes and promote a waiting user's queued shape."""
    return enqueue_summary_refresh(
        descriptor,
        client_factory=_client,
        registry_index=_REGISTRY_INDEX,
        queue_ttl_seconds=_QUEUE_TTL_SECONDS,
    )


def refresh_summary_shape(
    session: Session, descriptor: dict[str, Any], *, can_publish: Callable[[], bool] | None = None
) -> bool:
    """Build and atomically publish one shape if its revision is not current."""

    parsed = parse_descriptor(descriptor)
    request = parsed["request"]
    # Ahead of any query: an invalid shape leaves the session clean.
    validate_cohort_group_filters(parsed["group_filters"], request.group_by)
    context = cache_context_for_descriptor(session, parsed, summary_cache_context)
    if context is None or context.read_only:
        return False
    shape = shape_description(parsed)
    # Indexes shapes registered before the superset index existed; idempotent.
    shape_id = summary_shape_id(str(context.stable_prefix), parsed["branch_id"])
    index_shape(_client(), shape_id, shape, ttl_seconds=_REGISTRY_TTL_SECONDS)
    current = read_cached_cohort_index(context, session=session) or read_cached_cohort_projection(
        context, session=session
    )
    if current is not None and current.fresh:
        guard = publication_guard(session, shape_id) if can_publish else nullcontext(True)
        with guard as acquired:
            if not acquired or (can_publish is not None and not can_publish()):
                return False
            if ensure_snapshot(context, session):
                if request.projection is None:
                    ensure_pages(context, session)
                    ensure_requested_proof(
                        session, _client(), context, parsed, summary_cache_context
                    )
                    ensure_slices(session, context, shape)
                record_verified(
                    _client(), session, shape_id, context.revision, _REGISTRY_TTL_SECONDS
                )
                return False
    if current is not None and not current.fresh and not revision_has_settled(_client(), context):
        # A stale projection is still being served. Wait for the source
        # revision to stop changing before paying for a rebuild; the next
        # sweep looks again. A shape with nothing to serve skips this wait.
        return False
    lock_key = _refresh_lock_key(context)
    redis_client = _client()
    lock = SummaryWorkerLease(redis_client, lock_key)
    if not lock.acquire():
        return False
    try:
        sources = discover_all_sources(session, parsed, discover_cached_cohort_sources)
        # Only narrow summaries use larger batches; wide summaries keep the existing bound.
        narrow = len(parsed["property_names"]) * max(1, len(request.windows)) <= 16
        # One aggregation at a time on this session: parallel child sessions
        # multiplied database memory and left this one idle in transaction.
        summaries = summarize_cached_cohort(
            session,
            sources=sources,
            project_id=parsed["project_id"],
            tenant_id=parsed["tenant_id"],
            property_names=parsed["property_names"],
            request=request,
            group_filters=parsed["group_filters"],
            chunk_size=1000 if narrow else COHORT_QUERY_CHUNK_SIZE,
            max_workers=1,
        )
        session.commit()  # Reads are done: never hold a transaction across publication.
        if context.open_inputs:
            checked = cache_context_for_descriptor(session, parsed, summary_cache_context)
            if checked is None or checked.revision != context.revision:
                return False
        guard = publication_guard(session, shape_id) if can_publish else nullcontext(True)
        with guard as acquired:
            if not acquired or not lock.owned() or (can_publish is not None and not can_publish()):
                return False
            if not write_cached_cohort_summaries(
                context,
                summaries,
                value_fields=request.value_fields,
                request=request,
                session=session,
            ):
                raise RuntimeError("Summary projection snapshot could not be published")
            if context.open_inputs and request.projection is None:
                record_proof(redis_client, context, sources)
            if request.projection is None:
                publish_pages(context, summaries, value_fields=request.value_fields)
                publish_slices(session, context, shape, summaries)
            record_verified(
                redis_client, session, shape_id, context.revision, _REGISTRY_TTL_SECONDS
            )
            return True
    finally:
        lock.release()


def due_summary_shapes(session: Session, descriptors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return due_shapes(session, _client(), descriptors)


def note_refresh_success(descriptor: dict[str, Any]) -> None:
    """A refresh returned without raising: the shape is no longer failing."""

    clear_failure(_client(), str(descriptor.get("_shape_id")))


def note_refresh_failure(descriptor: dict[str, Any]) -> tuple[int, float] | None:
    """Back off a shape whose refresh raised; returns ``(failures, retry_not_before)``."""

    return record_failure(_client(), str(descriptor.get("_shape_id")), _REGISTRY_TTL_SECONDS)


def collect_unserved_shapes(
    session: Session, descriptors: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Collect shapes that should no longer be kept warm and return the rest.

    A shape is collected, with its serving entries, when its project branch is
    no longer active (archived, merged, discarded or deleted). Refreshing such
    a shape can only fail and used to burn a job slot every sweep.
    """

    kept: list[dict[str, Any]] = []
    branch_active: dict[str, bool] = {}
    for descriptor in descriptors:
        raw_branch = descriptor.get("branch_id")
        if raw_branch is not None:
            if raw_branch not in branch_active:
                branch_active[raw_branch] = project_branch_is_active(
                    session, required_uuid(raw_branch)
                )
            if not branch_active[raw_branch]:
                forget_summary_shape(descriptor, session)
                continue
        kept.append(descriptor)
    return kept


def collect_idle_shapes(session: Session, max_idle_days: int | None = None) -> int:
    """Collect shapes no read has named for the idle window, and orphaned snapshots."""

    days = settings.ontology_summary_idle_shape_days if max_idle_days is None else max_idle_days
    cutoff = time.time() - days * 86_400
    try:
        client = _client()
        # Shapes registered before the last-read index existed get a first
        # read time now, so an upgrade never collects a live shape.
        index_ids = cast(list[Any], client.zrange(_REGISTRY_INDEX, 0, -1))
        if index_ids:
            client.zadd(
                _LAST_READ_INDEX, {_text_value(item): time.time() for item in index_ids}, nx=True
            )
        idle = [
            _text_value(item)
            for item in cast(list[Any], client.zrangebyscore(_LAST_READ_INDEX, "-inf", cutoff))
        ]
    except redis.RedisError as exc:
        logger.warning("Summary projection idle collection unavailable: %s", exc)
        return 0
    collected = sum(1 for shape_id in idle if _forget_shape_id(shape_id, session=session))
    try:
        registered = {_text_value(item) for item in index_ids} - set(idle)
        collected += summary_snapshot_store.delete_orphans(session, registered, days)
        # Re-measure the Redis summary keyspace so the byte budget tracks reality.
        summary_redis_budget.measure_if_due(client)
    except (SQLAlchemyError, redis.RedisError) as exc:
        session.rollback()
        logger.warning("Summary snapshot orphan collection failed: %s", exc)
    return collected


def forget_summary_shape(descriptor: dict[str, Any], session: Session | None = None) -> bool:
    """Remove a shape's registry entries and its serving state (snapshot included)."""

    shape_id = descriptor.get("_shape_id")
    return isinstance(shape_id, str) and _forget_shape_id(shape_id, descriptor, session)


def _forget_least_recently_read(count: int) -> None:
    shape_ids = cast(list[Any], _client().zrange(_LAST_READ_INDEX, 0, count - 1))
    for shape_id in shape_ids:
        _forget_shape_id(_text_value(shape_id))


def _unindex(client: redis.Redis, shape_id: str, descriptor: dict[str, Any]) -> None:
    """Drop a shape from the superset index; a descriptor that expired names nothing to look up."""

    if "request" not in descriptor:
        return
    unindex_shape(client, shape_id, shape_description(parse_descriptor(descriptor)))


def _forget_shape_id(
    shape_id: str, descriptor: dict[str, Any] | None = None, session: Session | None = None
) -> bool:
    try:
        client = _client()
        if descriptor is None:
            raw = client.get(_descriptor_key(shape_id))
            descriptor = json.loads(_text_value(raw)) if raw is not None else {}
        stable_prefix = descriptor.get("_stable_prefix")
        if isinstance(stable_prefix, str):
            with selected_branch_scope(optional_uuid(descriptor.get("branch_id"))):
                delete_serving_state(stable_prefix)
        _unindex(client, shape_id, descriptor)
        if session is not None:
            summary_snapshot_store.delete_shape(session, shape_id)
        pipeline = client.pipeline(transaction=False)
        pipeline.delete(
            _descriptor_key(shape_id),
            _queue_key(shape_id),
            _promotion_key(shape_id),
            *state_keys(shape_id),
        )
        pipeline.zrem(_REGISTRY_INDEX, shape_id)
        pipeline.zrem(_LAST_READ_INDEX, shape_id)
        pipeline.execute()
        return True
    except (redis.RedisError, SQLAlchemyError, BranchScopeViolation, ValueError, TypeError) as exc:
        # One shape that cannot be collected is skipped, never fatal to the sweep.
        if session is not None:
            session.rollback()
        logger.warning("Summary projection shape %s could not be collected: %s", shape_id, exc)
        return False


def _descriptor_key(shape_id: str) -> str:
    return f"{_REGISTRY_PREFIX}:{shape_id}"


def _refresh_lock_key(context: SummaryCacheContext) -> str:
    return branch_mutable_key(str(context.stable_prefix), "refresh")


def _text_value(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _client() -> redis.Redis:
    return cache_client()


__all__ = [
    "collect_idle_shapes",
    "collect_unserved_shapes",
    "due_summary_shapes",
    "forget_summary_shape",
    "note_refresh_failure",
    "note_refresh_success",
    "refresh_summary_shape",
    "register_summary_shape",
    "registered_summary_shapes",
    "queue_summary_shape_refresh",
]
