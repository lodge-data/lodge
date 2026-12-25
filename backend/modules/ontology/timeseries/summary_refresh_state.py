"""Scheduling state for registered summary shapes: what the sweep may skip.

Two pieces of Redis state, both under the shape's registry key family so they
live and die with its descriptor, let the periodic sweep skip shapes that need
no job:

* the *verified revision*: the source revision at which a worker last found
  the shape current (fresh, or just published, with its durable snapshot at
  that revision).  A shape whose verified
  revision equals the project branch's current revision needs no job.
* the *failure backoff*: a failure count and a retry-not-before time, so a
  shape that cannot be built is retried on an exponential schedule instead of
  every tick.

The revision depends on (tenant, project, branch, open-input mode), so the
sweep computes it once per group of shapes. A foreground read skips queueing
only when its serving state is current and its verified revision matches.
"""

from __future__ import annotations

import json
import logging
import random
import time
from typing import Any, cast

import redis
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.namespace import branch_mutable_key
from backend.modules.ontology.timeseries import summary_snapshot_store
from backend.modules.ontology.timeseries.summary_descriptor import (
    cache_context_for_descriptor,
    parse_descriptor,
)
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    summary_cache_context,
)
from backend.modules.ontology.timeseries.summary_subset_index import (
    LAST_READ_INDEX,
    REGISTRY_PREFIX,
)

logger = logging.getLogger(__name__)

BACKOFF_BASE_SECONDS = 60
BACKOFF_CAP_SECONDS = 6 * 3_600
_BACKOFF_JITTER = 0.2
_REVISION_SEEN_TTL_SECONDS = 3_600
_GroupKey = tuple[Any, Any, Any, bool]


def _verified_key(shape_id: str) -> str:
    return f"{REGISTRY_PREFIX}:{shape_id}:verified"


def _failure_key(shape_id: str) -> str:
    return f"{REGISTRY_PREFIX}:{shape_id}:failure"


def state_keys(shape_id: str) -> tuple[str, str]:
    """Every scheduling key of one shape, for deletion when the shape is forgotten."""

    return _verified_key(shape_id), _failure_key(shape_id)


def record_verified(
    redis_client: redis.Redis,
    session: Session,
    shape_id: str,
    revision: str | None,
    ttl_seconds: int,
) -> None:
    """Remember that the shape is current at ``revision``.

    Only once the durable snapshot holds that revision: snapshot writes log and
    swallow their own failures, and a shape whose snapshot write failed must
    stay due so the next sweep repairs it.
    """

    if revision is None:
        return
    try:
        if summary_snapshot_store.revision_of(session, shape_id) != revision:
            logger.info("Summary shape %s snapshot is not at the current revision", shape_id)
            return
    except SQLAlchemyError:
        session.rollback()
        logger.warning("Summary projection snapshot revision check failed", exc_info=True)
        return
    try:
        redis_client.set(_verified_key(shape_id), revision, ex=ttl_seconds)
    except redis.RedisError:
        logger.warning("Summary projection verified revision not recorded", exc_info=True)


def clear_failure(redis_client: redis.Redis, shape_id: str) -> None:
    """End a shape's backoff after a refresh that did not raise."""

    try:
        redis_client.delete(_failure_key(shape_id))
    except redis.RedisError:
        logger.warning("Summary projection failure backoff not cleared", exc_info=True)


def record_failure(
    redis_client: redis.Redis, shape_id: str, ttl_seconds: int, now: float | None = None
) -> tuple[int, float] | None:
    """Count one failed refresh and return ``(failures, retry_not_before)``."""

    now = time.time() if now is None else now
    try:
        raw = redis_client.get(_failure_key(shape_id))
        failures = (int(json.loads(_text(raw))["failures"]) if raw is not None else 0) + 1
        delay = BACKOFF_BASE_SECONDS * 2 ** min(failures - 1, 16)
        delay *= random.uniform(1 - _BACKOFF_JITTER, 1 + _BACKOFF_JITTER)
        retry_at = now + min(BACKOFF_CAP_SECONDS, delay)
        redis_client.set(
            _failure_key(shape_id),
            json.dumps({"failures": failures, "retry_at": retry_at}),
            ex=ttl_seconds,
        )
        return failures, retry_at
    except (redis.RedisError, ValueError, KeyError, TypeError):
        logger.warning("Summary projection failure backoff not recorded", exc_info=True)
        return None


def revision_has_settled(redis_client: redis.Redis, context: SummaryCacheContext) -> bool:
    """Trailing-edge debounce on the source revision.

    The first sighting of a revision is recorded and a rebuild is refused until
    the same revision has been observed for the debounce window.
    """

    window = settings.ontology_summary_refresh_debounce_seconds
    if window <= 0:
        return True
    key = branch_mutable_key(str(context.stable_prefix), "revision-seen")
    now = time.time()
    try:
        raw = redis_client.get(key)
        if raw is not None:
            seen_revision, _, seen_at = _text(raw).partition("|")
            if seen_revision == context.revision:
                return now - float(seen_at) >= window
        redis_client.set(key, f"{context.revision}|{now}", ex=_REVISION_SEEN_TTL_SECONDS)
    except (redis.RedisError, ValueError):
        # Debounce is an optimization; never let it withhold a rebuild.
        return True
    return False


def _group_key(descriptor: dict[str, Any]) -> _GroupKey:
    return (
        descriptor.get("tenant_id"),
        descriptor.get("project_id"),
        descriptor.get("branch_id"),
        descriptor.get("open_inputs") is True,
    )


def _current_revision(session: Session, group: list[dict[str, Any]]) -> str | None:
    """The group's source revision, or None when it cannot be computed right now."""

    for descriptor in group:
        try:
            parsed = parse_descriptor(descriptor)
        except (KeyError, TypeError, ValueError):
            continue
        try:
            with selected_branch_scope(parsed["branch_id"]):
                context = cache_context_for_descriptor(session, parsed, summary_cache_context)
        except Exception:
            # One group's failure must not stop the sweep for every other
            # group: its shapes are queued and the worker reports the error.
            session.rollback()
            logger.warning(
                "Summary projection revision check failed for project %s",
                descriptor.get("project_id"),
                exc_info=True,
            )
            return None
        return None if context is None or context.read_only else context.revision
    return None


def due_shapes(
    session: Session, redis_client: redis.Redis, descriptors: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The descriptors the sweep should queue; every other one is skipped.

    A group whose revision cannot be computed keeps queueing its shapes, so
    nothing is stranded behind an unavailable source.  Skipped shapes move to
    the back of the registry ordering exactly as a queued shape does, so a
    registry larger than one pass still rotates through every shape.
    """

    if not descriptors:
        return []
    ids = [str(descriptor.get("_shape_id")) for descriptor in descriptors]
    try:
        verified = cast(list[Any], redis_client.mget([_verified_key(item) for item in ids]))
        failures = cast(list[Any], redis_client.mget([_failure_key(item) for item in ids]))
        pipeline = redis_client.pipeline(transaction=False)
        for shape_id in ids:
            pipeline.zscore(LAST_READ_INDEX, shape_id)
        last_reads = pipeline.execute()
    except redis.RedisError:
        logger.warning("Summary projection scheduling state unavailable", exc_info=True)
        return descriptors
    groups: dict[_GroupKey, list[dict[str, Any]]] = {}
    for descriptor in descriptors:
        groups.setdefault(_group_key(descriptor), []).append(descriptor)
    revisions: dict[_GroupKey, str | None] = {}
    now = time.time()
    due: list[dict[str, Any]] = []
    skipped: list[str] = []
    for descriptor, shape_id, seen, failure, last_read in zip(
        descriptors, ids, verified, failures, last_reads, strict=True
    ):
        if not should_keep_warm(last_read, now) or _in_backoff(failure, now):
            skipped.append(shape_id)
            continue
        group = _group_key(descriptor)
        if group not in revisions:
            revisions[group] = _current_revision(session, groups[group])
        revision = revisions[group]
        if revision is not None and seen is not None and _text(seen) == revision:
            skipped.append(shape_id)
        else:
            due.append(descriptor)
    _advance(redis_client, skipped, now)
    return due


def should_keep_warm(last_read: float | None, now: float) -> bool:
    """Unknown read activity fails open; idle shapes stay available on demand."""
    return last_read is None or last_read >= now - settings.ontology_summary_warm_idle_days * 86_400


def in_failure_backoff(redis_client: redis.Redis, shape_id: str) -> bool:
    """Whether a failed shape must still wait before any refresh is queued."""

    return _in_backoff(redis_client.get(_failure_key(shape_id)), time.time())


def _in_backoff(raw: Any, now: float) -> bool:
    if raw is None:
        return False
    try:
        return float(json.loads(_text(raw))["retry_at"]) > now
    except (ValueError, KeyError, TypeError):
        return False


def _advance(redis_client: redis.Redis, shape_ids: list[str], now: float) -> None:
    if not shape_ids:
        return
    try:
        # xx: a shape forgotten while the pass ran must not be resurrected.
        redis_client.zadd(f"{REGISTRY_PREFIX}:index", {item: now for item in shape_ids}, xx=True)
    except redis.RedisError:
        logger.warning("Summary projection sweep order not advanced", exc_info=True)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


__all__ = [
    "BACKOFF_BASE_SECONDS",
    "BACKOFF_CAP_SECONDS",
    "clear_failure",
    "due_shapes",
    "in_failure_backoff",
    "record_failure",
    "record_verified",
    "revision_has_settled",
    "state_keys",
    "should_keep_warm",
]
