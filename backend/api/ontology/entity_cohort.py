"""Governed entity discovery and aggregation for time-series cohorts."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.cohort_visibility_cache import projection_visibility
from backend.api.ontology.entity_batch_models import (
    MAX_COLUMNAR_SUMMARY_CELLS,
    MAX_SUMMARY_CELLS,
)
from backend.api.ontology.entity_cohort_page import governed_owner_page, read_complete_summary_page
from backend.api.ontology.entity_cohort_projection import (
    empty_visible_projection,
    render_cohort_projection,
)
from backend.api.ontology.entity_cohort_restricted import read_restricted_projection
from backend.api.ontology.entity_cohort_sources import cohort_sources, readable_summaries
from backend.api.ontology.entity_read_recorder import ReadRecorder
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.property_filters import parse_property_filters
from backend.modules.ontology.timeseries.cohort import (
    CohortSource,
    summarize_cached_cohort,
    validate_cohort_group_filters,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import (
    build_summary_index,
)
from backend.modules.ontology.timeseries.summary_page_cache import read_manifest
from backend.modules.ontology.timeseries.summary_projection import register_summary_shape
from backend.modules.ontology.timeseries.summary_projection_wait import (
    SummaryProjectionCold,
    warming_error,
)
from backend.modules.ontology.timeseries.summary_result_cache import (
    CachedCohortIndex,
    CachedCohortProjection,
    read_cached_cohort_index,
    read_cached_cohort_projection,
    read_cached_cohort_summaries,
    read_cached_summaries,
    summary_cache_context,
    summary_singleflight,
    write_cached_cohort_summaries,
    write_cached_summaries,
)
from backend.modules.ontology.timeseries.summary_subset import read_superset_projection
from backend.modules.ontology.timeseries.summary_subset_index import ShapeDescription
from backend.modules.ontology.timeseries.summary_window_projection import (
    cohort_shape_dimensions,
    read_window_projection,
)
from backend.modules.ontology.timeseries.summary_wire import encode_summary_items
from backend.modules.ontology.timeseries.visibility import visible_timeseries_property_names
from backend.modules.permissions.data_access.rules import AccessOperation


def read_timeseries_summary_cohort(
    *,
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    recorder: ReadRecorder,
    cohort: Any,
    summary: HistorySummaryRequest,
    as_of: datetime,
    property_names: list[str],
    compute_gate: Callable[[], None],
) -> dict[str, Any]:
    """Return one access-filtered cursor page from a complete packed cohort.

    Owners are the records row-level security shows the caller that the
    ``aggregate`` operation admits; entity rows are hydrated for ``read``.

    ``compute_gate`` is called immediately before foreground source discovery or
    summarization, the only expensive paths here. A read answered from a packed
    projection or the summary cache never calls it, so it never takes a summary
    slot.
    """

    window_count = max(1, len(summary.windows))
    cell_budget = (
        MAX_COLUMNAR_SUMMARY_CELLS if summary.wire_format == "columnar" else MAX_SUMMARY_CELLS
    )
    effective_limit = min(
        cohort.limit,
        max(1, cell_budget // (len(property_names) * window_count)),
    )

    try:
        property_filters = parse_property_filters(cohort.prop)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        validate_cohort_group_filters(cohort.group_filters, summary.group_by)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    shape_dimensions = cohort_shape_dimensions(cohort, property_filters)
    cache_context = summary_cache_context(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        branch_id=current_project_branch_id(),
        property_names=frozenset(property_names),
        request=summary,
        shape_dimensions=shape_dimensions,
        allow_open_inputs=True,
        # A projection read answers from the shape's last-complete state, which
        # stays reachable while a data build leaves the revision incomputable.
        serve_last_complete=summary.projection is not None,
    )
    projection_mode = summary.projection is not None
    # Snapshots are accelerators; current authorization still applies below.
    cached_index = (
        read_cached_cohort_index(cache_context, session=session) if projection_mode else None
    )
    window_index = (
        read_window_projection(session, cache_context, summary, property_names, shape_dimensions)
        if projection_mode and (cached_index is None or not cached_index.fresh)
        else None
    )
    if window_index is not None:
        cached_index = window_index
    pages = read_manifest(cache_context) if not projection_mode else None
    warm_projection = (
        read_cached_cohort_projection(cache_context, session=session)
        if cached_index is None and pages is None
        else None
    )
    # A read that only narrows a registered broader shape (one program of a
    # season) is answered from that shape's rows rather than registering and
    # building a shape of its own; see summary_subset.
    superset_projection = (
        read_superset_projection(
            session,
            base=cache_context,
            read=ShapeDescription(
                tenant_id=tenant_id,
                project_id=project_id,
                branch_id=current_project_branch_id(),
                property_names=frozenset(property_names),
                request=summary,
                group_filters=cohort.group_filters,
                shape_dimensions=shape_dimensions,
            ),
        )
        if cache_context is not None
        and not projection_mode
        and pages is None
        and (warm_projection is None or not warm_projection.fresh)
        else None
    )
    served_by_superset = superset_projection is not None and (
        warm_projection is None or superset_projection.fresh
    )
    if served_by_superset:
        warm_projection = superset_projection
    elif window_index is None:
        register_summary_shape(
            cache_context,
            tenant_id=tenant_id,
            project_id=project_id,
            branch_id=current_project_branch_id(),
            property_names=property_names,
            request=summary,
            group_filters=cohort.group_filters,
            shape_dimensions=shape_dimensions,
            current_serving_state=(
                pages is not None
                or (cached_index is not None and cached_index.fresh)
                or (projection_mode and warm_projection is not None and warm_projection.fresh)
            ),
        )
    if projection_mode and cohort.cursor is not None:
        raise HTTPException(status_code=422, detail="Summary projections do not support cursors.")
    if projection_mode:
        # Projection reads are an asynchronous materialization contract. A
        # complete or last-complete packed cohort is safe to render below,
        # after current authorization is applied; a cold miss must not fall
        # through to raw source discovery in the foreground request.
        if cached_index is None and warm_projection is not None:
            cached_index = CachedCohortIndex(
                build_summary_index(warm_projection.summaries, summary),
                warm_projection.revision,
                warm_projection.fresh,
            )
        if cached_index is None:
            if cache_context is None:
                empty = empty_visible_projection(
                    session=session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    entity_type=cohort.entity_type,
                    property_filters=property_filters,
                    recorder=recorder,
                    summary=summary,
                    property_names=property_names,
                    as_of=as_of,
                    requested_limit=cohort.limit,
                )
                if empty is not None:
                    return empty
                return read_restricted_projection(
                    session=session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    cohort=cohort,
                    summary=summary,
                    property_names=property_names,
                    property_filters=property_filters,
                    as_of=as_of,
                    recorder=recorder,
                    compute_gate=compute_gate,
                )
            # The endpoint waits for the first build outside its summary slot
            # and database session, then reads again.
            raise SummaryProjectionCold(cache_context)
    # A fresh complete projection serves every cursor page of the cohort.
    use_warm_projection = warm_projection is not None and (
        warm_projection.fresh or served_by_superset
    )
    restricted_sources = None
    if cached_index is not None or use_warm_projection or pages is not None:
        sources: list[CohortSource] = []
    else:
        sources, restricted_sources = cohort_sources(
            session,
            cache_context=cache_context,
            project_id=project_id,
            tenant_id=tenant_id,
            property_names=property_names,
            summary=summary,
            group_filters=cohort.group_filters,
            compute_gate=compute_gate,
        )
    if cached_index is not None:
        owner_ids = sorted(
            (uuid.UUID(str(owner_id)) for owner_id in cached_index.index.get("owners", {})),
            key=str,
        )
    elif use_warm_projection:
        if warm_projection is None:
            raise warming_error()
        owner_ids = sorted(warm_projection.summaries, key=str)
    elif pages is not None:
        owner_ids = pages.owners
    else:
        owner_ids = sorted({source.owner_id for source in sources}, key=str)

    def visible_rows(
        entity_ids: list[uuid.UUID], operation: AccessOperation = "aggregate"
    ) -> dict[uuid.UUID, Any]:
        def fetch(ids: list[uuid.UUID]) -> list[Any]:
            visibility = entity_visibility(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                entity_type=cohort.entity_type,
                entity_ids=ids,
                property_filters=property_filters,
                correlated_property_filters=True,
                world_only=False,
                operation=operation,
            )
            return visibility.projection_rows()

        # Only projection reads reuse decisions, under the response-cache fence.
        rows = (
            projection_visibility(entity_ids, operation=operation, fetch=fetch)
            if projection_mode
            else fetch(entity_ids)
        )
        return {row.entity_id: row for row in rows}

    def after_cursor(entity_ids: list[uuid.UUID]) -> list[uuid.UUID]:
        if cohort.cursor is None:
            return entity_ids
        return [entity_id for entity_id in entity_ids if str(entity_id) > str(cohort.cursor)]

    if projection_mode and cached_index is not None:
        visible_by_id = visible_rows(owner_ids)
        return render_cohort_projection(
            session=session,
            project_id=project_id,
            recorder=recorder,
            summary=summary,
            cached_index=cached_index,
            ordered_ids=after_cursor(
                [entity_id for entity_id in owner_ids if entity_id in visible_by_id]
            ),
            visible_by_id=visible_by_id,
            property_names=property_names,
            as_of=as_of,
            requested_limit=cohort.limit,
            # Transition rows name entities: they also need the read operation.
            row_visible_ids=(
                set(visible_rows(owner_ids, "read"))
                if summary.transitions is not None and summary.transitions.rows != "none"
                else None
            ),
        )
    # Visibility and hydration are per-entity decisions, so a page needs only
    # the owners it can return. Walk them in cursor order, one page plus the
    # has-more probe at a time (doubling while the page stays short, for a
    # caller who can see few owners), instead of governing and hydrating the
    # whole cohort on every page (all 7,367 owners for each 4,803-row page).
    initial_visible_ids = set(visible_rows(owner_ids)) if restricted_sources is not None else None
    readable, entity_rows, has_more = governed_owner_page(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        cohort=cohort,
        owner_ids=after_cursor(owner_ids),
        limit=effective_limit,
        visible_rows=visible_rows,
    )
    page_ids = [entity.id for entity in readable]
    # The packed value is a raw revision-fenced accelerator, just like the
    # per-entity cache. Intersect it with this request's already governed page;
    # never let cached membership decide which entities or properties are visible.
    use_packed_cohort_cache = pages is None and cohort.cursor is None and not has_more
    projection_meta: dict[str, Any] = {
        "status": "miss",
        "fresh": False,
    }
    current_cached = (
        read_cached_cohort_summaries(cache_context)
        if use_packed_cohort_cache and warm_projection is None
        else None
    )
    projection = warm_projection if use_warm_projection else None
    if current_cached is not None:
        projection = CachedCohortProjection(
            current_cached,
            cache_context.revision if cache_context else None,
            True,
        )
    elif use_packed_cohort_cache and projection is None:
        projection = read_cached_cohort_projection(
            cache_context,
            expected_owner_ids=set(owner_ids),
            session=session,
        )
    packed_summaries = projection.summaries if projection is not None else None
    if projection is not None:
        projection_meta = {
            "status": "current" if projection.fresh else "stale",
            "fresh": projection.fresh,
            "revision": projection.revision,
        }
    if pages is not None:
        cohort_summaries = read_complete_summary_page(
            session, cache_context, pages, owner_ids, page_ids
        )
        missing_ids = []
        projection_meta = {
            "status": "current",
            "fresh": True,
            "revision": cache_context.revision if cache_context else None,
        }
    elif packed_summaries is not None:
        cohort_summaries = {
            entity_id: packed_summaries.get(entity_id, []) for entity_id in page_ids
        }
        missing_ids = [entity_id for entity_id in page_ids if entity_id not in packed_summaries]
    elif use_packed_cohort_cache:
        packed_summaries = {}
        cohort_summaries = {}
        missing_ids = page_ids
    else:
        cohort_summaries, missing_ids = read_cached_summaries(cache_context, page_ids)
    missing_set = set(missing_ids)
    if missing_ids:
        compute_gate()
        with summary_singleflight(cache_context) as leader:
            if not leader:
                if use_packed_cohort_cache:
                    waited = read_cached_cohort_summaries(cache_context)
                    if waited is not None:
                        if packed_summaries is None:
                            packed_summaries = {}
                        packed_summaries = waited
                        cohort_summaries = {
                            entity_id: packed_summaries.get(entity_id, []) for entity_id in page_ids
                        }
                        missing_ids = [
                            entity_id for entity_id in page_ids if entity_id not in packed_summaries
                        ]
                    else:
                        missing_ids = page_ids
                else:
                    waited, missing_ids = read_cached_summaries(cache_context, page_ids)
                    cohort_summaries.update(waited)
            missing_set = set(missing_ids)
            selected_sources = [source for source in sources if source.owner_id in missing_set]
            try:
                if missing_ids:
                    computed = summarize_cached_cohort(
                        session,
                        sources=selected_sources,
                        project_id=project_id,
                        tenant_id=tenant_id,
                        property_names=property_names,
                        request=summary,
                        group_filters=cohort.group_filters,
                        denied_source_fields=(
                            restricted_sources.denied_fields if restricted_sources else None
                        ),
                    )
                    for entity_id in missing_ids:
                        computed.setdefault(entity_id, [])
                    cohort_summaries.update(computed)
                    if use_packed_cohort_cache:
                        if packed_summaries is None:
                            packed_summaries = {}
                        packed_summaries.update(computed)
                        write_cached_cohort_summaries(
                            cache_context,
                            packed_summaries,
                            value_fields=summary.value_fields,
                            request=summary,
                        )
                        projection_meta = {
                            "status": "current",
                            "fresh": True,
                            "revision": cache_context.revision if cache_context else None,
                        }
                    else:
                        write_cached_summaries(
                            cache_context, computed, value_fields=summary.value_fields
                        )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
    readable_names = visible_timeseries_property_names(
        session,
        entities=readable,
        property_names=property_names,
        operation="aggregate",
    )
    required = {summary.anchor_property, *summary.group_by}
    cohort_summaries = {
        entity.id: readable_summaries(
            cohort_summaries.get(entity.id, []), readable_names.get(entity.id, {}), required
        )
        for entity in readable
    }
    items = [
        {
            "entity_id": str(entity.id),
            "entity": entity_rows[entity.id],
            "values": [],
            "summaries": cohort_summaries.get(entity.id, []),
        }
        for entity in readable
        if cohort_summaries.get(entity.id)
    ]
    items, summary_format = encode_summary_items(
        items, property_names=property_names, request=summary
    )
    if restricted_sources is not None:
        restricted_sources.verify(session)
        if set(visible_rows(owner_ids)) != initial_visible_ids:
            raise warming_error()
        if (
            visible_timeseries_property_names(
                session, entities=readable, property_names=property_names, operation="aggregate"
            )
            != readable_names
        ):
            raise warming_error()
    recorder(
        session,
        surface="ontology.timeseries_summary_cohort",
        details={"entity_count": len(items), "cohort": True},
    )
    return {
        "as_of": as_of,
        "items": items,
        **({"summary_format": summary_format} if summary_format is not None else {}),
        "summaries_complete": True,
        "summary_window": {"start": summary.start, "end": summary.end},
        "summary_projection": projection_meta,
        "requested_limit": cohort.limit,
        "effective_limit": effective_limit,
        "has_more": has_more,
        "next_cursor": str(page_ids[-1]) if has_more and page_ids else None,
    }


__all__ = ["read_timeseries_summary_cohort"]
