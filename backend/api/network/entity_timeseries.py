"""Valid-time property snapshots for the Network Analysis entity inspector."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.ontology.entity_history_access import read_history_targets
from backend.core.auth.base import AuthUser
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.timeseries import (
    TIMESERIES_ERROR_STATUS,
    TimeSeriesReadError,
    read_entity_timeseries_snapshot,
)
from backend.modules.ontology.timeseries.visibility import visible_snapshot_values
from backend.modules.permissions.data_access.public_embed import public_embed_hidden
from backend.modules.permissions.data_access.record_admission import withheld_fields

router = APIRouter()


class TimeSeriesSnapshotValueRead(BaseModel):
    property_name: str
    value_type: str
    value: Any
    observed_at: datetime | None
    first_observed_at: datetime | None
    last_observed_at: datetime | None
    has_open_ended_interval: bool
    source_count: int


class EntityTimeSeriesSnapshotRead(BaseModel):
    entity_id: uuid.UUID
    as_of: datetime
    values: list[TimeSeriesSnapshotValueRead]


_SOURCES_WITH_HIDDEN_VALUES = text(
    "SELECT EXISTS (SELECT 1 FROM unnest(CAST(:ids AS uuid[])) source(id) "
    "WHERE source.id = ANY (ARRAY(SELECT lodge_property_hidden_entities())))"
)


def _hide_values_of_sources(session: Session, source_ids: list[uuid.UUID]) -> bool:
    """Whether a resolved link's source record holds a value the caller may not read.

    Row-level security withholds every time-series row of a record with such a
    value. The canonical record's history includes its sources' observations,
    so the link withholds that history the same way.
    """
    return bool(session.execute(_SOURCES_WITH_HIDDEN_VALUES, {"ids": source_ids}).scalar_one())


@router.get(
    "/entity/{entity_id}/timeseries-snapshot",
    response_model=EntityTimeSeriesSnapshotRead,
)
def get_entity_timeseries_snapshot(
    entity_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    as_of: datetime = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> EntityTimeSeriesSnapshotRead:
    """Resolve all queryable timeline properties at one bounded instant."""

    with ExitStack() as stack, get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        # Row-level security already hid any record the caller cannot read.
        targets = read_history_targets(
            session, stack, entity_id=entity_id, project_id=project_id, user=user
        )
        entity = targets[-1]
        if public_embed_hidden(session, project_id, AssetKind.ENTITY, [t.id for t in targets]):
            raise HTTPException(status_code=404, detail="Entity not found")
        try:
            snapshot = read_entity_timeseries_snapshot(
                session,
                entity=entity,
                tenant_id=entity.tenant_id,
                as_of=as_of,
            )
        except TimeSeriesReadError as exc:
            raise HTTPException(
                status_code=TIMESERIES_ERROR_STATUS.get(exc.kind, 500),
                detail=exc.detail,
            ) from exc
        values = visible_snapshot_values(session, entities=[entity], snapshots=[snapshot])
        sources = [target.id for target in targets[:-1]]
        if sources and _hide_values_of_sources(session, sources):
            values[snapshot.entity_id] = []
        # A resolved link shows the canonical record's history, so fields the
        # source record withholds stay withheld too.
        source_withheld: set[str] = set()
        for names in withheld_fields(
            session, project_id, AssetKind.ENTITY, sources, "read"
        ).values():
            source_withheld.update(names)
        return EntityTimeSeriesSnapshotRead(
            entity_id=entity.id,
            as_of=as_of,
            values=[
                TimeSeriesSnapshotValueRead(**value)
                for value in values[snapshot.entity_id]
                if value["property_name"] not in source_withheld
            ],
        )
