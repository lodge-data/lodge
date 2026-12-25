"""Shared revision-keyed cache for governed time-series summary projections."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
from typing import Any, Sequence, cast

import redis
from sqlalchemy import text
from sqlmodel import Session

from backend.core.project_branches.namespace import branch_mutable_key
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.timeseries import summary_redis_budget
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cache_storage import (
    SERVING_TTL_SECONDS as _TTL_SECONDS,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    cache_client as _client,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    decode_payload as _decode_payload,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    encode_payload as _encode_payload,
)
from backend.modules.ontology.timeseries.summary_cache_storage import (
    project_value_fields as _project_value_fields,
)
from backend.modules.ontology.timeseries.summary_projection_cache import (
    CachedCohortIndex,
    CachedCohortProjection,
    read_cached_cohort_index,
    read_cached_cohort_projection,
    read_cached_cohort_sources,
    read_cached_cohort_summaries,
    write_cached_cohort_sources,
    write_cached_cohort_summaries,
)
from backend.modules.ontology.timeseries.summary_sources import (
    DIRECT_SUMMARY_OBSERVATIONS_SQL,
    SUMMARY_SOURCES_SQL,
    sources_available,
)

logger = logging.getLogger(__name__)
_PREFIX = "ontology:timeseries-summary:v12"
_REDIS_BATCH_SIZE = 500


@dataclass(frozen=True)
class SummaryCacheContext:
    prefix: str
    stable_prefix: str | None = None
    revision: str | None = None
    # True when the source revision cannot be computed right now (a data build
    # is mid-flight) but the shape is known. Such a context can find the
    # shape's last-complete serving state through its stable pointer and must
    # never publish anything: it has no revision to key a write by.
    read_only: bool = False
    #: Owner of the shape, for the durable Postgres snapshot of its projection.
    project_id: uuid.UUID | None = None
    tenant_id: uuid.UUID | None = None
    # Open inputs can share a separate, current-only projection even when the
    # project also contains unrelated restricted content.
    open_inputs: bool = False


@dataclass
class _SummaryFlight:
    lock: Lock
    waiters: int = 0


_SUMMARY_FLIGHTS: dict[str, _SummaryFlight] = {}
_SUMMARY_FLIGHTS_GUARD = Lock()


@contextmanager
def summary_singleflight(context: SummaryCacheContext | None) -> Iterator[bool]:
    """Serialize cold computation for one revision- and shape-keyed summary.

    This is deliberately process-local: Redis remains the shared result cache,
    while the lock prevents concurrent request threads in one API process from
    repeating the same cold database work. Callers must read the cache again
    after waiting because the first request may have populated it.
    """
    if context is None:
        yield True
        return
    key = context.prefix
    with _SUMMARY_FLIGHTS_GUARD:
        flight = _SUMMARY_FLIGHTS.get(key)
        if flight is None:
            flight = _SummaryFlight(lock=Lock(), waiters=1)
            _SUMMARY_FLIGHTS[key] = flight
            leader = True
        else:
            flight.waiters += 1
            leader = False
    flight.lock.acquire()
    try:
        yield leader
    finally:
        flight.lock.release()
        with _SUMMARY_FLIGHTS_GUARD:
            flight.waiters -= 1
            if flight.waiters == 0 and _SUMMARY_FLIGHTS.get(key) is flight:
                del _SUMMARY_FLIGHTS[key]


def summary_cache_context(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    property_names: frozenset[str],
    request: HistorySummaryRequest,
    shape_dimensions: dict[str, Any] | None = None,
    allow_mixed_owners: bool = False,
    serve_last_complete: bool = False,
    allow_open_inputs: bool = False,
    force_open_inputs: bool = False,
) -> SummaryCacheContext | None:
    """Build a revision that changes with every normalized source publication.

    Direct observations are normally kept on the uncached path. Explicit
    entity-id batches may opt into a mixed-owner namespace after excluding
    affected owners from cache reads; cohort reads reject direct observations
    for any property used by the summary.

    ``serve_last_complete`` is for readers that answer from the shape's
    last-complete projection. While a data build leaves a source's coverage
    incomplete there is no revision to compute, yet the shape's stable
    pointer is still valid: a read-only context lets that reader keep serving
    instead of failing for the whole duration of the build.

    When only unrelated project content is restricted, a conservative proof
    admits a separate current-only cache for open inputs. It must never use a
    last-complete revision, since an old revision may predate a restriction.
    """
    from backend.modules.permissions.data_access.caller_dependence import summary_inputs_are_open
    from backend.modules.permissions.data_access.shared_reads import unrestricted_project_access

    unrestricted = unrestricted_project_access(session, project_id)
    open_inputs = force_open_inputs or not unrestricted
    data_version: str | None = None
    if open_inputs and not (allow_open_inputs or force_open_inputs):
        return None
    # A project can have no classified assets while its table rows still have
    # individual access requirements. Shared cohorts require both proofs.
    if not summary_inputs_are_open(session, project_id):
        return None
    if open_inputs:
        from backend.modules.ontology.read_cache.fence import read_fence
        from backend.modules.ontology.timeseries.summary_input_versions import (
            summary_input_triggers_installed,
        )

        fence = read_fence(
            session,
            project_id=project_id,
            entity_type=(shape_dimensions or {}).get("cohort_entity_type"),
        )
        if (
            not fence.triggers_installed
            or fence.own_writes
            or not summary_input_triggers_installed(session)
        ):
            return None
        data_version = fence.data_version
    if not allow_mixed_owners and _has_direct_observations(
        session, tenant_id=tenant_id, project_id=project_id, property_names=property_names
    ):
        return None
    rows = (
        session.execute(
            text(SUMMARY_SOURCES_SQL),
            {"tenant_id": tenant_id, "project_id": project_id, "branch_id": branch_id},
        )
        .mappings()
        .all()
    )
    revision_unavailable = not sources_available(rows)
    if revision_unavailable and (open_inputs or not serve_last_complete):
        return None
    revision = (
        None
        if revision_unavailable
        else hashlib.sha256(
            json.dumps(
                {
                    "graph_revision": active_entity_graph_revision_id(
                        session, project_id=project_id
                    ),
                    "sources": [dict(row) for row in rows],
                    **({"data_version": data_version} if open_inputs else {}),
                },
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
    )
    shape = _shape_hash(property_names, request, shape_dimensions)
    namespace = f"{_PREFIX}-open" if open_inputs else _PREFIX
    stable_prefix = f"{namespace}:{tenant_id}:{project_id}:shape:{shape}"
    return SummaryCacheContext(
        f"{namespace}:{tenant_id}:{project_id}:{revision or 'unavailable'}:{shape}",
        stable_prefix=stable_prefix,
        revision=revision,
        read_only=revision is None,
        project_id=project_id,
        tenant_id=tenant_id,
        open_inputs=open_inputs,
    )


def _shape_hash(
    property_names: frozenset[str],
    request: HistorySummaryRequest,
    shape_dimensions: dict[str, Any] | None,
) -> str:
    return hashlib.sha256(
        json.dumps(
            {
                "properties": sorted(property_names),
                "start": request.start.isoformat(),
                "end": request.end.isoformat(),
                "anchor": request.anchor_property,
                "groups": request.group_by,
                "timestamp_mode": request.timestamp_mode,
                "include_source_refs": request.include_source_refs,
                "value_fields": (
                    sorted(set(request.value_fields)) if request.value_fields is not None else None
                ),
                "windows": [window.model_dump(mode="json") for window in request.windows],
                "projection": (
                    request.projection.shape_key() if request.projection is not None else None
                ),
                "shape_dimensions": shape_dimensions or {},
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def context_for_shape(
    base: SummaryCacheContext,
    *,
    property_names: frozenset[str],
    request: HistorySummaryRequest,
    shape_dimensions: dict[str, Any],
) -> SummaryCacheContext:
    """Another shape's context at ``base``'s source revision.

    The revision depends only on the project, tenant and branch, so a reader that
    already computed it for one shape names any other shape of the same project
    without a second revision query. The prefixes match what
    ``summary_cache_context`` builds for the same inputs.
    """

    shape = _shape_hash(property_names, request, shape_dimensions)
    namespace = f"{_PREFIX}-open" if base.open_inputs else _PREFIX
    return SummaryCacheContext(
        f"{namespace}:{base.tenant_id}:{base.project_id}:{base.revision or 'unavailable'}:{shape}",
        stable_prefix=f"{namespace}:{base.tenant_id}:{base.project_id}:shape:{shape}",
        revision=base.revision,
        read_only=base.read_only,
        project_id=base.project_id,
        tenant_id=base.tenant_id,
        open_inputs=base.open_inputs,
    )


def read_cached_summaries(
    context: SummaryCacheContext | None, entity_ids: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, list[dict[str, Any]]], list[uuid.UUID]]:
    if context is None or not entity_ids:
        return {}, entity_ids
    try:
        client = _client()
        values: list[Any] = []
        for index in range(0, len(entity_ids), _REDIS_BATCH_SIZE):
            batch = entity_ids[index : index + _REDIS_BATCH_SIZE]
            values.extend(cast(list[Any], client.mget([_key(context, item) for item in batch])))
    except redis.RedisError as exc:
        logger.warning("Time-series summary cache unavailable: %s", exc)
        return {}, entity_ids
    found: dict[uuid.UUID, list[dict[str, Any]]] = {}
    missing: list[uuid.UUID] = []
    for entity_id, value in zip(entity_ids, values, strict=True):
        if value is None:
            missing.append(entity_id)
        else:
            try:
                decoded = _decode_payload(value)
            except (json.JSONDecodeError, TypeError, UnicodeDecodeError, zlib.error):
                missing.append(entity_id)
                continue
            if not isinstance(decoded, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("values"), dict)
                for item in decoded
            ):
                missing.append(entity_id)
                continue
            found[entity_id] = decoded
    return found, missing


def write_cached_summaries(
    context: SummaryCacheContext | None,
    summaries: dict[uuid.UUID, list[dict[str, Any]]],
    *,
    value_fields: Sequence[str] | None = None,
) -> None:
    if context is None or context.read_only or not summaries:
        return
    try:
        client = _client()
        items = list(summaries.items())
        for index in range(0, len(items), _REDIS_BATCH_SIZE):
            encoded = [
                (
                    _key(context, entity_id),
                    _encode_payload(_project_value_fields(value, value_fields)),
                )
                for entity_id, value in items[index : index + _REDIS_BATCH_SIZE]
            ]
            if not summary_redis_budget.write(client, dict(encoded), ttl=_TTL_SECONDS):
                return
    except (redis.RedisError, ValueError) as exc:
        logger.warning("Time-series summary cache write skipped: %s", exc)


def _key(context: SummaryCacheContext, entity_id: uuid.UUID) -> str:
    return branch_mutable_key(context.prefix, entity_id)


def _has_direct_observations(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    property_names: frozenset[str],
) -> bool:
    return bool(
        session.execute(
            text(DIRECT_SUMMARY_OBSERVATIONS_SQL),
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "property_names": list(property_names),
            },
        ).scalar_one()
    )


__all__ = [
    "CachedCohortIndex",
    "CachedCohortProjection",
    "SummaryCacheContext",
    "context_for_shape",
    "read_cached_summaries",
    "read_cached_cohort_summaries",
    "read_cached_cohort_projection",
    "read_cached_cohort_index",
    "read_cached_cohort_sources",
    "summary_cache_context",
    "summary_singleflight",
    "write_cached_summaries",
    "write_cached_cohort_summaries",
    "write_cached_cohort_sources",
]
