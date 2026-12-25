"""Read a cohort's source set using the appropriate caller-specific path."""

from __future__ import annotations

import uuid
from typing import Any, Callable

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.restricted_cohort_sources import (
    RestrictedCohortSources,
    restricted_cohort_sources,
)
from backend.modules.ontology.timeseries.cohort import CohortSource, discover_cached_cohort_sources
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    read_cached_cohort_sources,
    write_cached_cohort_sources,
)
from backend.modules.permissions.data_access.caller_dependence import summary_inputs_are_open


def cohort_sources(
    session: Session,
    *,
    cache_context: SummaryCacheContext | None,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: list[str],
    summary: HistorySummaryRequest,
    group_filters: dict[str, list[str]],
    compute_gate: Callable[[], None],
) -> tuple[list[CohortSource], RestrictedCohortSources | None]:
    cached = read_cached_cohort_sources(cache_context)
    if cached is not None:
        return [CohortSource(*item) for item in cached], None
    compute_gate()
    try:
        if cache_context is None and not summary_inputs_are_open(session, project_id):
            restricted = restricted_cohort_sources(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                property_names=property_names,
                request=summary,
                group_filters=group_filters,
            )
            return list(restricted.sources), restricted
        sources = discover_cached_cohort_sources(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            request=summary,
            property_names=property_names,
            group_filters=group_filters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    write_cached_cohort_sources(
        cache_context,
        [(item.source_ref_id, item.source_entity_id, item.owner_id) for item in sources],
    )
    return sources, None


def readable_summaries(
    summaries: list[dict[str, Any]], allowed: Any, required: set[str]
) -> list[dict[str, Any]]:
    """Keep only the property aggregates this caller may read.

    A summary whose properties are all readable is returned as is; copying it
    would rebuild hundreds of thousands of identical stats mappings per page.
    """
    if not required.issubset(allowed):
        return []
    return [
        item
        if all(name in allowed for name in item["values"])
        else {**item, "values": {n: v for n, v in item["values"].items() if n in allowed}}
        for item in summaries
    ]
