"""The entity brief: what this touches, what is going on around it, and a
named-parts score -- read from the ontology's own relationships and time
bindings, admitted the same way as the detail read."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.entities import readable_entity
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.insights.brief_read import compute_entity_brief
from backend.modules.ontology.insights.prepared import BriefRequest, read_prepared_brief
from backend.modules.ontology.insights.service import (
    BRIEF_SCORE_PROPERTY,
    MAX_SIGNAL_DAYS,
    SCORES_LIMIT_MAX,
    parse_glance_properties,
    recorded_scores,
)
from backend.modules.permissions.data_access.public_embed import public_embed_denials

router = APIRouter()


@router.get("/entity/{entity_id}/brief")
def get_entity_brief(
    entity_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    score_property: Optional[str] = Query(
        default=None,
        max_length=128,
        description=(
            "A numeric property read off the entity and its neighbours for the "
            "score's linked_score part, e.g. a country instability index."
        ),
    ),
    signal_days: int = Query(default=7, ge=1, le=MAX_SIGNAL_DAYS),
    glance_properties: Optional[str] = Query(
        default=None,
        max_length=1024,
        description=(
            "Comma-separated numeric properties each neighbour is shown with, "
            "e.g. change_pct,cii_score. At most eight."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """What this entity touches, what is going on around it, and a score
    made of named parts. See docs/api/entity-brief.md."""

    now = datetime.now(timezone.utc)
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        entity = readable_entity(session, project_id, entity_id, user)
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        glance = parse_glance_properties(glance_properties)
        prepared = read_prepared_brief(
            session,
            entity=entity,
            project=project,
            request=BriefRequest(score_property, signal_days, tuple(glance)),
        )
        if prepared is not None:
            return prepared

        brief = compute_entity_brief(
            session,
            entity=entity,
            project=project,
            score_property=score_property,
            signal_days=signal_days,
            now=now,
            glance_properties=glance,
            include_nearby=True,
        )
        return brief


@router.get("/entity-scores")
def list_entity_scores(
    project_id: uuid.UUID = Query(...),
    entity_type: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=SCORES_LIMIT_MAX),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Every entity with a recorded brief score in the last week, biggest
    move first: the read behind a "what changed" list. See
    docs/api/entity-brief.md."""

    now = datetime.now(timezone.utc)
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        rows = recorded_scores(
            session,
            project=project,
            entity_type=entity_type,
            now=now,
            limit=limit,
        )
        denials = public_embed_denials(
            session, project_id, AssetKind.ENTITY, [uuid.UUID(row["id"]) for row in rows]
        )
        released = [
            row
            for row in rows
            if not denials.get(uuid.UUID(row["id"]), frozenset()) & {"", BRIEF_SCORE_PROPERTY}
        ]
        return {"as_of": now.isoformat(), "entity_type": entity_type, "rows": released}
