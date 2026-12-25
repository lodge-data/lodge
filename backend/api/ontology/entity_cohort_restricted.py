"""Caller-specific summary projections over individually admitted sources."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any, Callable

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.ontology.entity_cohort_projection import render_cohort_projection
from backend.api.ontology.entity_read_recorder import ReadRecorder
from backend.api.ontology.restricted_cohort_sources import restricted_cohort_sources
from backend.api.ontology.restricted_projection_cache import read_index, write_index
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.property_filters import PropertyFilter
from backend.modules.ontology.read_model_entity_summaries import ActiveEntitySummary
from backend.modules.ontology.timeseries.cohort import summarize_cached_cohort
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_index import build_summary_index
from backend.modules.ontology.timeseries.summary_projection_wait import warming_error
from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortIndex
from backend.modules.ontology.timeseries.visibility import visible_timeseries_property_names
from backend.modules.permissions.data_access.rules import AccessOperation


def read_restricted_projection(
    *,
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    cohort: Any,
    summary: HistorySummaryRequest,
    property_names: list[str],
    property_filters: list[PropertyFilter],
    as_of: datetime,
    recorder: ReadRecorder,
    compute_gate: Callable[[], None],
) -> dict[str, Any]:
    compute_gate()
    try:
        admitted = restricted_cohort_sources(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            property_names=property_names,
            request=summary,
            group_filters=cohort.group_filters,
        )
        owner_ids = sorted({source.owner_id for source in admitted.sources}, key=str)

        def visible_rows(operation: AccessOperation) -> dict[uuid.UUID, Any]:
            rows = entity_visibility(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                entity_type=cohort.entity_type,
                entity_ids=owner_ids,
                property_filters=property_filters,
                correlated_property_filters=True,
                world_only=False,
                operation=operation,
            ).projection_rows()
            return {row.entity_id: row for row in rows}

        visible = visible_rows("aggregate")
        sources = [source for source in admitted.sources if source.owner_id in visible]
        read_visible = (
            set(visible_rows("read"))
            if summary.transitions is not None and summary.transitions.rows != "none"
            else set()
        )
        entities = [
            ActiveEntitySummary(
                id=owner,
                project_id=project_id,
                entity_type=row.entity_type,
                canonical_name=row.canonical_name,
                mention_count=row.mention_count,
            )
            for owner, row in visible.items()
        ]

        def permissions() -> tuple[dict[uuid.UUID, set[str]], dict[uuid.UUID, set[str]]]:
            aggregate = visible_timeseries_property_names(
                session, entities=entities, property_names=property_names, operation="aggregate"
            )
            readable = visible_timeseries_property_names(
                session,
                entities=[entity for entity in entities if entity.id in read_visible],
                property_names=property_names,
                operation="read",
            )
            return aggregate, readable

        aggregate_names, read_names = permissions()
        revision = hashlib.sha256(
            json.dumps(
                [
                    admitted.proof.key,
                    sorted(property_names),
                    cohort.group_filters,
                    summary.model_dump(
                        mode="json", exclude={"projection": {"transitions": {"cursor", "limit"}}}
                    ),
                    [
                        (str(source.source_ref_id), str(source.owner_id))
                        for source in admitted.sources
                    ],
                    admitted.denied_fields,
                    sorted(map(str, visible)),
                    sorted(map(str, read_visible)),
                    sorted((str(key), sorted(value)) for key, value in aggregate_names.items()),
                    sorted((str(key), sorted(value)) for key, value in read_names.items()),
                ],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

        index = read_index(revision)
        cache_miss = index is None
        if index is None:
            values = summarize_cached_cohort(
                session,
                sources=sources,
                project_id=project_id,
                tenant_id=tenant_id,
                property_names=property_names,
                request=summary,
                group_filters=cohort.group_filters,
                denied_source_fields=admitted.denied_fields,
            )
            index = build_summary_index(values, summary)

        def record_checked(session: Session, *, surface: str, details: dict[str, Any]) -> None:
            admitted.verify(session)
            if set(visible_rows("aggregate")) != set(visible):
                raise warming_error()
            if summary.transitions is not None and summary.transitions.rows != "none":
                if set(visible_rows("read")) != read_visible:
                    raise warming_error()
            if permissions() != (aggregate_names, read_names):
                raise warming_error()
            if cache_miss:
                write_index(revision, index)
            recorder(session, surface=surface, details=details)

        return render_cohort_projection(
            session=session,
            project_id=project_id,
            recorder=record_checked,
            summary=summary,
            cached_index=CachedCohortIndex(index, revision, True),
            ordered_ids=[owner for owner in owner_ids if owner in visible],
            visible_by_id=visible,
            property_names=property_names,
            as_of=as_of,
            requested_limit=cohort.limit,
            row_visible_ids=read_visible,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
