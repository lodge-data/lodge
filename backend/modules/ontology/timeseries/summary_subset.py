"""Answer a narrow cohort summary read from a broader registered shape.

A cohort read names a shape: entity type, properties, grouping, windows and the
group filters. Every distinct filter value set is its own shape, so a read that
only restricts a grouping dimension of a shape that already exists (one program
of a season, one position of a gender) is cold on its first visit and keeps
evicting its siblings from the bounded registry, although every row it needs is
already in the broader shape's projection.

A request R is served from a registered shape S, by filtering S's packed rows
instead of registering and building a shape for R, when all of these hold:

* S and R have the same tenant, project, branch, entity type, entity property
  filters, window span, windows, anchor, grouping, timestamp mode and source-ref
  setting (the shape *family*), and neither is an aggregate projection;
* S's group filters restrict only dimensions R also restricts, and to at least
  the values R asks for (R only adds restrictions, or narrows S's own);
* R's properties are a subset of S's and still include the anchor and every
  grouping property (a missing grouping property would turn its value to null in
  R's rows but not in S's);
* R's value fields are a subset of S's (or S keeps every field).

The rows R receives are S's rows whose group value for every filtered dimension
is among R's values, with S's properties and value fields cut down to R's: the
same rows the cohort read keeps when it filters a freshly aggregated shape. The
result is only a packed projection. Authorization is untouched: the caller
treats it exactly as it treats R's own warm projection, applying current object,
property and marking policy to it afterwards.

Where the two differ. R's own build aggregates only the sources whose own series
contain one of R's filter values, while S's build aggregates every source of an
owner and aligns them on timestamp (the lowest source id supplying each
property). They produce the same rows unless one owner has a source that does
not match R's filter and shares a timestamp with one that does; then S's row
reflects both sources, which is also what the unfiltered cohort reports.

Lookup is indexed. A registered shape is stored in a Redis hash per family and
per set of filtered dimensions, so a request reads at most one hash for each
subset of its own filter dimensions instead of scanning the registry.

Large shapes are also stored split by one group dimension so a request names
its slices and decodes only those. Open-input reads use current, revision-fenced
Redis slices and require a proof that each owner has only one source. A missing
proof, slice, or cache budget falls back to the ordinary governed read.
"""

from __future__ import annotations

import logging
import time
import uuid
import zlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import redis
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.modules.ontology.timeseries import (
    summary_partition_store,
    summary_result_cache,
    summary_slice_cache,
    summary_snapshot_store,
)
from backend.modules.ontology.timeseries.cohort import discover_cached_cohort_sources
from backend.modules.ontology.timeseries.summary_cache_storage import (
    decode_payload,
    project_value_fields,
)
from backend.modules.ontology.timeseries.summary_projection_cache import (
    CachedCohortProjection,
    read_cached_cohort_projection,
    read_cached_cohort_sources,
    summary_shape_id,
    write_cached_cohort_sources,
)
from backend.modules.ontology.timeseries.summary_projection_wait import warming_error
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    context_for_shape,
)
from backend.modules.ontology.timeseries.summary_slices import partition_dimension, slice_key
from backend.modules.ontology.timeseries.summary_subset_index import (
    LAST_READ_INDEX,
    ShapeDescription,
    find_supersets,
)
from backend.modules.ontology.timeseries.summary_subset_proof import (
    request_proof,
    source_uniqueness,
)

logger = logging.getLogger(__name__)

#: Candidates tried per read, best first. Each costs a snapshot lookup, and the
#: first one with a servable projection answers, so a handful bounds the work
#: when several registered shapes could serve but none has been built.
_MAX_CANDIDATES_TRIED = 8


def _row_kept(row: Any, filters: Mapping[str, Sequence[str]]) -> bool:
    group = row.get("group") if isinstance(row, dict) else None
    return isinstance(group, dict) and all(
        group.get(name) in values for name, values in filters.items()
    )


def _cut_down(
    rows: list[dict[str, Any]], *, stored: Mapping[str, Any], read: ShapeDescription
) -> list[dict[str, Any]]:
    """Cut stored rows down to the properties and value fields the read asked for."""

    if read.property_names != set(stored["p"]):
        allowed = read.property_names
        rows = [
            {
                **row,
                "values": {name: value for name, value in row["values"].items() if name in allowed},
            }
            for row in rows
        ]
    return project_value_fields(rows, read.request.value_fields)


def _assemble(
    items: Iterable[tuple[str, int, dict[str, Any]]],
    *,
    stored: Mapping[str, Any],
    read: ShapeDescription,
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Group kept rows by owner, in the order the shape holds them."""

    by_owner: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for owner_id, position, row in items:
        if _row_kept(row, read.group_filters):
            by_owner.setdefault(owner_id, []).append((position, row))
    return {
        uuid.UUID(owner_id): _cut_down(
            [row for _, row in sorted(rows, key=lambda item: item[0])], stored=stored, read=read
        )
        for owner_id, rows in sorted(by_owner.items())
    }


def _from_slices(
    session: Session,
    shape_id: str,
    dimension: str,
    *,
    current_revision: str | None,
    stored: Mapping[str, Any],
    read: ShapeDescription,
) -> tuple[dict[uuid.UUID, list[dict[str, Any]]], str | None, bool] | None:
    """Rows of the slices the read names, with the revision they were built at."""

    snapshot_revision = summary_snapshot_store.revision_of(session, shape_id)
    values = [slice_key(value) for value in read.group_filters[dimension]]
    sliced = summary_partition_store.load(session, shape_id, values)
    if (
        snapshot_revision is None
        or sliced is None
        or sliced.dimension != dimension
        or sliced.revision != snapshot_revision
    ):
        return None
    items = (
        (owner_id, position, row)
        for payload in sliced.payloads.values()
        for owner_id, position, row in decode_payload(payload)
    )
    rows = _assemble(items, stored=stored, read=read)
    return rows, sliced.revision, sliced.revision == current_revision


def _from_snapshot(
    session: Session,
    context: SummaryCacheContext,
    *,
    stored: Mapping[str, Any],
    read: ShapeDescription,
) -> tuple[dict[uuid.UUID, list[dict[str, Any]]], str | None, bool] | None:
    projection = read_cached_cohort_projection(context, session=session)
    if projection is None:
        return None
    items = (
        (str(owner_id), position, row)
        for owner_id, rows in projection.summaries.items()
        for position, row in enumerate(rows)
    )
    return _assemble(items, stored=stored, read=read), projection.revision, projection.fresh


def read_superset_projection(
    session: Session, *, base: SummaryCacheContext, read: ShapeDescription
) -> CachedCohortProjection | None:
    """The read's rows from the best registered shape that can serve it, or ``None``.

    ``base`` is the read's own context: it supplies the revision to compare with and
    names the read's own shape, which never serves itself. A candidate that cannot
    be reached is skipped; the caller falls back to the ordinary path when none serves.
    """

    if base.revision is None or base.stable_prefix is None:
        return None
    client = summary_result_cache._client()
    try:
        candidates = find_supersets(
            client,
            read,
            exclude_shape_id=summary_shape_id(base.stable_prefix, read.branch_id),
        )
    except redis.RedisError as exc:
        logger.warning("Summary superset lookup unavailable: %s", exc)
        return None
    requested = False

    def request_one(context: SummaryCacheContext, shape_id: str) -> None:
        nonlocal requested
        if not requested and summary_slice_cache.should_backfill(context):
            requested = True
            request_proof(client, context, shape_id)

    for shape_id, stored in candidates[:_MAX_CANDIDATES_TRIED]:
        served = _serve_from(
            session, client, shape_id, stored, base=base, read=read, request_backfill=request_one
        )
        if served is not None:
            return served
    return None


def _serve_from(
    session: Session,
    client: redis.Redis,
    shape_id: str,
    stored: Mapping[str, Any],
    *,
    base: SummaryCacheContext,
    read: ShapeDescription,
    request_backfill: Callable[[SummaryCacheContext, str], None],
) -> CachedCohortProjection | None:
    request = read.request.model_copy(update={"value_fields": stored["v"]})
    context = context_for_shape(
        base,
        property_names=frozenset(stored["p"]),
        request=request,
        shape_dimensions={**read.shape_dimensions, "cohort_group_filters": stored["f"]},
    )
    if context.stable_prefix is None or shape_id != summary_shape_id(
        context.stable_prefix, read.branch_id
    ):
        # The registered shape is not the one its entry describes; never trust it.
        return None
    try:
        dimension = partition_dimension(read.request.group_by, stored["f"])
        if context.open_inputs:
            if dimension is None or dimension not in read.group_filters:
                return None
            unique = source_uniqueness(client, context)
            if unique is not True:
                if unique is None:
                    request_backfill(context, shape_id)
                return None
            values = [slice_key(value) for value in read.group_filters[dimension]]
            hot = summary_slice_cache.load(context, values)
            if hot is None or hot.dimension != dimension:
                request_backfill(context, shape_id)
                return None
            sources = read_cached_cohort_sources(base)
            if sources is None:
                discovered = discover_cached_cohort_sources(
                    session,
                    project_id=read.project_id,
                    tenant_id=read.tenant_id,
                    request=read.request,
                    property_names=list(read.property_names),
                    group_filters=read.group_filters,
                )
                sources = [
                    (source.source_ref_id, source.source_entity_id, source.owner_id)
                    for source in discovered
                ]
                write_cached_cohort_sources(base, sources)
            _require_current_open_inputs(session, base, read)
            items = (
                (owner_id, position, row)
                for payload in hot.payloads.values()
                for owner_id, position, row in decode_payload(payload)
            )
            summaries = _assemble(items, stored=stored, read=read)
            summaries = {owner_id: summaries.get(owner_id, []) for _, _, owner_id in sources}
            _touch(client, shape_id)
            return CachedCohortProjection(summaries, context.revision, True)
        sliced = (
            _from_slices(
                session,
                shape_id,
                dimension,
                current_revision=base.revision,
                stored=stored,
                read=read,
            )
            if dimension is not None and dimension in read.group_filters
            else None
        )
        served = sliced or _from_snapshot(session, context, stored=stored, read=read)
        if served is None:
            return None
        summaries, revision, fresh = served
    except (SQLAlchemyError, ValueError, TypeError, zlib.error) as exc:
        session.rollback()
        logger.warning("Summary superset %s could not serve a read: %s", shape_id, exc)
        return None
    _touch(client, shape_id)
    from backend.modules.ontology.timeseries.summary_read_activity import note_shape

    note_shape(shape_id)
    return CachedCohortProjection(summaries, revision, fresh)


def _require_current_open_inputs(
    session: Session, base: SummaryCacheContext, read: ShapeDescription
) -> None:
    """Refuse a slice if its source or access fence changed while it was read."""
    try:
        current = summary_result_cache.summary_cache_context(
            session,
            tenant_id=read.tenant_id,
            project_id=read.project_id,
            branch_id=read.branch_id,
            property_names=read.property_names,
            request=read.request,
            shape_dimensions=read.shape_dimensions,
            allow_open_inputs=True,
            force_open_inputs=True,
        )
    except SQLAlchemyError as exc:
        raise warming_error() from exc
    if current is None or not current.open_inputs or current.revision != base.revision:
        raise warming_error()


def _touch(client: redis.Redis, shape_id: str) -> None:
    """Count the read for the shape that answered, so the registry keeps it warm."""

    try:
        client.zadd(LAST_READ_INDEX, {shape_id: time.time_ns() / 1_000_000_000}, xx=True)
    except redis.RedisError:
        logger.warning("Summary superset read was not recorded", exc_info=True)


__all__ = ["read_superset_projection"]
