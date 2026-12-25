"""The annotated relationship timeline behind an entity profile.

One request returns everything the profile timeline draws: the instants an
entity took part in something, the ranges a fact held over, and the plain-
language names for both. The alternative the UI used before was a relationship
read per scrubbed instant, which asked the database the same question hundreds
of times to answer one.

The payload is bounded by construction -- a capped scan, a per-lane annotation
cap, and a fixed-width density histogram for anything past it -- so an entity
with fifty thousand edges costs the same on the wire as one with fifty.
"""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_history_access import read_history_targets
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
    record_entity_content_disclosure,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes
from backend.modules.assets import AssetKind
from backend.modules.ontology.read_models.entity_timeline import (
    DEFAULT_MAX_ANNOTATIONS,
    DEFAULT_TIMELINE_SCAN,
    MAX_ANNOTATIONS_CEILING,
    MAX_TIMELINE_SCAN,
    read_entity_relationship_timeline,
)

router = APIRouter(prefix="/entities", tags=["ontology", "entities"])


class TimelineAnnotationModel(BaseModel):
    id: str
    kind: str
    label: str
    relationship_type: str
    relationship_label: str
    direction: str
    target_entity_id: str | None
    target_entity_type: str | None
    start: datetime
    end: datetime | None
    open_start: bool
    open_end: bool


class TimelineDensityBucketModel(BaseModel):
    start: datetime
    end: datetime
    count: int


class TimelineLaneModel(BaseModel):
    key: str
    label: str
    relationship_type: str
    direction: str
    count: int
    annotations: list[TimelineAnnotationModel]
    density: list[TimelineDensityBucketModel]
    truncated: bool


class EntityTimelineResponse(BaseModel):
    entity_id: str
    start: datetime | None
    end: datetime | None
    has_open_ended: bool
    lanes: list[TimelineLaneModel]
    undated_count: int
    scanned: int
    total: int
    truncated: bool


@router.get(
    "/{entity_id}/timeline",
    response_model=EntityTimelineResponse,
    dependencies=[Depends(require_scopes("read:entities"))],
)
def get_entity_timeline(
    request: Request,
    entity_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    scan_limit: int = Query(default=DEFAULT_TIMELINE_SCAN, ge=1, le=MAX_TIMELINE_SCAN),
    max_annotations: int = Query(default=DEFAULT_MAX_ANNOTATIONS, ge=1, le=MAX_ANNOTATIONS_CEILING),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return every dated relationship on this entity, grouped into lanes."""

    with ExitStack() as stack, get_session() as session:
        targets = read_history_targets(
            session, stack, entity_id=entity_id, project_id=project_id, user=user
        )
        entity = targets[-1]
        verify_project_capability(
            session, entity.project_id, user, "ontology.data.read", detail="Entity not found."
        )
        # Both records were read on the governed session, so row-level security
        # admitted them; a public read also needs each one's embed requirement.
        for target in targets:
            enforce_entity_content_read(
                session,
                target.project_id,
                user,
                asset_kind=AssetKind.ENTITY.value,
                asset_id=target.id,
            )
            enforce_object_operation(
                session,
                target,
                target_kind="entity",
                operation="read",
                not_found_detail="Entity not found.",
            )
        timeline = read_entity_relationship_timeline(
            session,
            entity,
            scan_limit=scan_limit,
            max_annotations=max_annotations,
        )
        record_entity_content_disclosure(
            session,
            request,
            entity.project_id,
            user,
            asset_type="ontology_entity_timeline",
            asset_id=entity.id,
            details={"annotation_lanes": len(timeline.lanes), "scanned": timeline.scanned},
        )
        session.commit()
        return timeline.payload()
