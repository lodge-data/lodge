"""Governed rendering for materialized time-series cohort projections."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.entity_read_recorder import ReadRecorder
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.property_filters import PropertyFilter
from backend.modules.ontology.read_model_entity_summaries import ActiveEntitySummary
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import render_summary_index
from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortIndex
from backend.modules.ontology.timeseries.summary_transitions import render_summary_transitions
from backend.modules.ontology.timeseries.visibility import visible_timeseries_property_names


def empty_visible_projection(
    *,
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str | None,
    property_filters: list[PropertyFilter],
    recorder: ReadRecorder,
    summary: HistorySummaryRequest,
    property_names: list[str],
    as_of: datetime,
    requested_limit: int,
) -> dict[str, Any] | None:
    """Render an empty result only when no eligible owner is visible at all."""
    visibility = entity_visibility(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        property_filters=property_filters,
        correlated_property_filters=True,
        world_only=False,
        operation="aggregate",
    )
    if visibility.has_any():
        return None
    return render_cohort_projection(
        session=session,
        project_id=project_id,
        recorder=recorder,
        summary=summary,
        cached_index=CachedCohortIndex({"owners": {}}, None, True),
        ordered_ids=[],
        visible_by_id={},
        property_names=property_names,
        as_of=as_of,
        requested_limit=requested_limit,
        row_visible_ids=set(),
    )


def render_cohort_projection(
    *,
    session: Session,
    project_id: uuid.UUID,
    recorder: ReadRecorder,
    summary: HistorySummaryRequest,
    cached_index: CachedCohortIndex,
    ordered_ids: list[uuid.UUID],
    visible_by_id: dict[uuid.UUID, Any],
    property_names: list[str],
    as_of: datetime,
    requested_limit: int,
    row_visible_ids: set[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Apply current access before rendering a cached projection.

    ``visible_by_id`` are the owners row-level security shows the caller and the
    ``aggregate`` operation admits; ``row_visible_ids`` the owners visible for
    ``read``. Counts are aggregates; transition rows name entities and carry their
    values, so a row is returned only for an entity the caller may also read.
    """

    candidates = [
        ActiveEntitySummary(
            id=entity_id,
            project_id=project_id,
            entity_type=visible_by_id[entity_id].entity_type,
            canonical_name=visible_by_id[entity_id].canonical_name,
            mention_count=visible_by_id[entity_id].mention_count,
        )
        for entity_id in ordered_ids
    ]
    readable_names = visible_timeseries_property_names(
        session,
        entities=candidates,
        property_names=property_names,
        operation="aggregate",
    )
    required = {summary.anchor_property, *summary.group_by}
    readable_ids = {
        entity.id for entity in candidates if required.issubset(readable_names.get(entity.id, {}))
    }
    projection_index = render_summary_index(cached_index.index, summary, readable_ids)
    transitions_request = summary.transitions
    needed = required | (transitions_request.read_properties() if transitions_request else set())
    row_entities: set[uuid.UUID] = set()
    if transitions_request is not None and transitions_request.rows != "none":
        row_candidates = [
            entity for entity in candidates if entity.id in (row_visible_ids or set())
        ]
        read_names = visible_timeseries_property_names(
            session,
            entities=row_candidates,
            property_names=property_names,
            operation="read",
        )
        row_entities = {
            entity.id for entity in row_candidates if needed.issubset(read_names.get(entity.id, {}))
        }
    transitions = _render_transitions(
        summary, cached_index, candidates, readable_names, needed, row_entities
    )
    recorder(
        session,
        surface="ontology.timeseries_summary_cohort_projection",
        details=projection_disclosure(len(readable_ids), transitions),
    )
    return {
        "as_of": as_of,
        "items": [],
        "summaries_complete": True,
        "summary_window": {"start": summary.start, "end": summary.end},
        "summary_projection": {
            "status": "current" if cached_index.fresh else "stale",
            "fresh": cached_index.fresh,
            "revision": cached_index.revision,
        },
        "summary_index": projection_index,
        **({"summary_transitions": transitions} if transitions is not None else {}),
        "requested_limit": requested_limit,
        "effective_limit": len(readable_ids),
        "has_more": False,
        "next_cursor": None,
    }


def projection_disclosure(entity_count: int, transitions: dict[str, Any] | None) -> dict[str, Any]:
    """What a projection read discloses; transition rows name individual entities."""

    details: dict[str, Any] = {"entity_count": entity_count, "cohort_projection": True}
    if transitions is not None:
        details["transition_rows"] = len(transitions["rows"])
    return details


def _render_transitions(
    summary: HistorySummaryRequest,
    cached_index: CachedCohortIndex,
    candidates: list[ActiveEntitySummary],
    readable_names: dict[uuid.UUID, Any],
    needed: set[str],
    row_entities: set[uuid.UUID],
) -> dict[str, Any] | None:
    """Transitions over entities whose every read property is readable to the caller.

    An entity missing any of them is absent from rows and counts alike, so a
    withheld property can never surface through a count or a move. Rows are
    further limited to ``row_entities``, the entities readable as records.
    """

    if summary.transitions is None:
        return None
    readable = {
        entity.id: entity.canonical_name
        for entity in candidates
        if needed.issubset(readable_names.get(entity.id, {}))
    }
    try:
        return render_summary_transitions(
            cached_index.index, summary, readable, row_entities={str(item) for item in row_entities}
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


__all__ = ["projection_disclosure", "render_cohort_projection"]
