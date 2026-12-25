"""Resolve an Entity's time-series property into actual values via
DuckDB-on-Parquet.

The entity stores a *pointer* into the source DataTable instead of
exploding the history into N entity rows. This endpoint dereferences
that pointer at query time -- the values never live in Postgres.

``GET /ontology/entities/{entity_id}/timeseries/{property_name}``
parameters:
* ``start`` / ``end`` (ISO 8601 datetime, inclusive) -- bound the
  time range. Both required to keep the read bounded; an unbounded
  query against a 10M-row CoinGecko fact table would OOM the box.
* ``granularity`` -- one of ``raw``, ``minute``, ``hour``, ``day``,
  ``month``, ``year``. Non-raw values bucket via DuckDB
  ``time_bucket`` and aggregate (mean for numeric, last for
  non-numeric) so the wire payload stays sane for long ranges.
* ``limit`` -- hard cap on returned points. Defaults to 10_000,
  max 50_000.

A property defined for the entity's type (by an active time-series mapping
or by direct observations on entities of that type) answers 200 with an
empty ``points`` list when this entity has no history for it. A property
name that is not defined, and one a public read may not embed, answer the
same 404 detail. A property whose protected values the caller is not cleared
for has no readable history: row-level security withholds every observation
and reference of that record. An entity the caller cannot read answers 404
"Entity not found." before the property is considered.

Authorization is ``read:entities`` plus project access via the
entity's project_id (``verify_project_access`` enforces tenant +
membership). The ref->DuckDB query itself lives in
``backend.modules.ontology.timeseries.service`` and is shared with
the agent's ``query_ontology`` surface, so both read through
identical SQL, caps, and coercion.
"""

from __future__ import annotations

import dataclasses
import uuid
from contextlib import ExitStack
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.api.ontology.entity_history_access import read_history_targets
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.timeseries import TIMESERIES_ERROR_STATUS
from backend.modules.ontology.timeseries.definitions import timeseries_property_not_found
from backend.modules.ontology.timeseries.service import (
    Granularity,
    TimeSeriesReadError,
    list_direct_observations_by_entity,
    list_entity_timeseries_refs,
    read_entity_timeseries,
    summarize_timeseries_sources,
)
from backend.modules.permissions.data_access.record_admission import withheld_fields

router = APIRouter(prefix="/entities", tags=["ontology", "entities"])

_DEFAULT_LIMIT = 10_000
_MAX_LIMIT = 50_000


class TimeSeriesPoint(BaseModel):
    timestamp: datetime
    value: Any
    source_ref_id: uuid.UUID | None = None
    observed_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    observation_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Set on a raw-granularity point read from a native observation; pass it to "
            "DELETE .../timeseries/{property_name}/observations/{observation_id}."
        ),
    )


class TimeSeriesResponse(BaseModel):
    entity_id: uuid.UUID
    property_name: str
    datatable_id: uuid.UUID | None
    timestamp_column: str | None
    value_column: str | None
    source_kind: str
    value_type: str
    granularity: Granularity
    start: datetime
    end: datetime
    point_count: int
    truncated: bool
    points: list[TimeSeriesPoint]


class TimeSeriesPropertySummary(BaseModel):
    property_name: str
    value_type: str
    datatable_id: uuid.UUID | None
    timestamp_column: str | None
    value_column: str | None
    source_kind: str
    source_count: int = Field(
        description=(
            "How many source refs back this property. >1 means the entity was "
            "merged and its timeline spans several source records."
        )
    )


def _entity_or_404(
    session: Session,
    stack: ExitStack,
    entity_id: uuid.UUID,
    user: AuthUser,
    *,
    project_id: uuid.UUID | None = None,
) -> tuple[Entity, ...]:
    """Load an entity the caller may read, or 404.

    Both handlers below need the identical preamble; sharing it keeps the
    listing path from drifting away from the read path's authorization: project
    access and export controls, row-level security on the governed session that
    loaded the records, and the embed requirement of a public read.
    """
    targets = read_history_targets(
        session, stack, entity_id=entity_id, project_id=project_id, user=user
    )
    for entity in targets:
        verify_project_access(session, entity.project_id, user, detail="Entity not found.")
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind=AssetKind.ENTITY.value,
            asset_id=entity.id,
        )
        verify_project_capability(
            session, entity.project_id, user, "ontology.data.read", detail="Entity not found."
        )
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            not_found_detail="Entity not found.",
        )
    return targets


@router.get(
    "/{entity_id}/timeseries",
    response_model=list[TimeSeriesPropertySummary],
    dependencies=[Depends(require_scopes("read:entities"))],
)
def list_entity_timeseries_properties(
    entity_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> list[TimeSeriesPropertySummary]:
    """Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.
    """
    with ExitStack() as stack, get_session() as session:
        targets = _entity_or_404(session, stack, entity_id, user, project_id=project_id)
        entity = targets[-1]
        refs_by_entity = list_entity_timeseries_refs(
            session,
            entity_ids=[entity.id],
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
        )
        observations_by_entity = list_direct_observations_by_entity(
            session, entity_ids=[entity.id], tenant_id=entity.tenant_id
        )
        summaries = summarize_timeseries_sources(
            refs_by_entity.get(entity.id, []),
            observations_by_entity.get(entity.id, []),
            project_id=entity.project_id,
        )
        # Discovery withholds what the read route would refuse, or the listing
        # names a property the read will not serve -- and names are signal.
        visible = {s.property_name for s in summaries}
        for target in targets:
            visible -= set(
                withheld_fields(
                    session, target.project_id, AssetKind.ENTITY, [target.id], "read"
                ).get(target.id, frozenset())
            )
        return [
            TimeSeriesPropertySummary(**dataclasses.asdict(summary))
            for summary in summaries
            if summary.property_name in visible
        ]


@router.get(
    "/{entity_id}/timeseries/{property_name}",
    response_model=TimeSeriesResponse,
    dependencies=[Depends(require_scopes("read:entities"))],
)
def get_entity_timeseries(
    entity_id: uuid.UUID,
    property_name: str,
    project_id: uuid.UUID | None = Query(default=None),
    start: datetime = Query(..., description="Inclusive start (ISO 8601)."),
    end: datetime = Query(..., description="Inclusive end (ISO 8601)."),
    granularity: Granularity = Query("raw"),
    limit: int = Query(_DEFAULT_LIMIT, ge=1, le=_MAX_LIMIT),
    source_ref_id: uuid.UUID | None = Query(default=None),
    materialization_run_id: uuid.UUID | None = Query(default=None),
    transaction_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> TimeSeriesResponse:
    with ExitStack() as stack, get_session() as session:
        targets = _entity_or_404(session, stack, entity_id, user, project_id=project_id)
        entity = targets[-1]
        for target in targets:
            # Same 404 the route uses for an unknown property, so a refusal
            # cannot be probed by comparing status codes.
            enforce_object_operation(
                session,
                target,
                target_kind="entity",
                operation="read",
                properties=[property_name],
                not_found_detail=timeseries_property_not_found(property_name),
            )
        try:
            read = read_entity_timeseries(
                session,
                entity=entity,
                property_name=property_name,
                tenant_id=entity.tenant_id,
                start=start,
                end=end,
                granularity=granularity,
                limit=limit,
                source_ref_id=source_ref_id,
                materialization_run_id=materialization_run_id,
                transaction_id=transaction_id,
            )
        except TimeSeriesReadError as exc:
            raise HTTPException(
                status_code=TIMESERIES_ERROR_STATUS.get(exc.kind, 500), detail=exc.detail
            ) from exc

        return TimeSeriesResponse(**dataclasses.asdict(read))
