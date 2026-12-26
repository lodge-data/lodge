"""Valid-time ontology relationship reads for entity profile timelines."""

import uuid
from contextlib import ExitStack
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import read_entity_ref
from backend.api.ontology.entity_schemas import EntityTombstone
from backend.api.ontology.relationship_schemas import (
    EntityRelationshipsResponse,
    RelationshipRow,
)
from backend.core.auth.base import AuthUser
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
)
from backend.modules.ontology.read_models.relationship_hydration import relationships_by_id
from backend.modules.ontology.read_models.revision import (
    canonical_relationship_rows_for_project,
)
from backend.modules.ontology.record_rendering import render_relationships

router = APIRouter()


def validate_relationship_time_window(
    *, valid_at: datetime | None, valid_from: datetime | None, valid_to: datetime | None
) -> None:
    if valid_at is not None and (valid_from is not None or valid_to is not None):
        raise HTTPException(
            status_code=422, detail="valid_at cannot be combined with valid_from or valid_to"
        )
    if (valid_from is None) != (valid_to is None):
        raise HTTPException(
            status_code=422, detail="valid_from and valid_to must be provided together"
        )
    if valid_from is not None and valid_to is not None:
        start = valid_from.replace(tzinfo=UTC) if valid_from.tzinfo is None else valid_from
        end = valid_to.replace(tzinfo=UTC) if valid_to.tzinfo is None else valid_to
        if start > end:
            raise HTTPException(status_code=422, detail="valid_from must not be after valid_to")


@router.get(
    "/relationships",
    # response_model=None so FastAPI does not also infer one from the return
    # annotation; without it the inferred `additionalProperties: true` object is
    # merged as a SIBLING of the $ref below, which some generators drop.
    response_model=None,
    responses={200: {"model": list[RelationshipRow]}},
)
def list_relationships(
    request: Request,
    project_id: uuid.UUID = Query(...),
    relationship_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=1001),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: AuthUser = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """List accepted canonical relationships in the selected project branch."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        # Row-level security and the operation's requirements decide which
        # edges and endpoints the page holds, before LIMIT.
        canonical_rows = canonical_relationship_rows_for_project(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            relationship_type=relationship_type,
            limit=limit,
            offset=offset,
        )
        relationships = relationships_by_id(
            session,
            [row.relationship_id for row in canonical_rows],
            project_id=project_id,
            tenant_id=tenant_id,
        )
        rendered_by_id = {
            uuid.UUID(str(rendered["id"])): rendered
            for rendered in render_relationships(
                session,
                project_id,
                [
                    relationships[row.relationship_id]
                    for row in canonical_rows
                    if row.relationship_id in relationships
                ],
            )
        }
        payload: list[dict[str, Any]] = []
        for canonical in canonical_rows:
            rendered = rendered_by_id.get(canonical.relationship_id)
            if rendered is None:
                continue
            payload.append(
                {
                    "id": str(canonical.relationship_id),
                    "from_entity_id": str(canonical.canonical_from_entity_id),
                    "to_entity_id": str(canonical.canonical_to_entity_id),
                    "relationship_type": rendered.get("relationship_type"),
                    "properties": rendered.get("properties") or {},
                }
            )
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_relationships",
            asset_id=project_id,
            details={"relationship_count": len(payload)},
        )
        return payload


@router.get(
    "/entities/{entity_id}/relationships",
    response_model=None,
    responses={
        200: {"model": EntityRelationshipsResponse},
        410: {"model": EntityTombstone, "description": "The entity was deleted."},
    },
)
def get_entity_relationships(
    entity_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    valid_at: datetime | None = Query(default=None),
    valid_from: datetime | None = Query(default=None),
    valid_to: datetime | None = Query(default=None),
    relationship_type: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=250, ge=1, le=1000),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.
    """

    validate_relationship_time_window(valid_at=valid_at, valid_from=valid_from, valid_to=valid_to)

    with ExitStack() as stack, get_session() as session:
        entity, redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=project_id, user=user
        )
        # The entity was read on the governed session, so row-level security
        # admitted it; a public read also needs its embed requirement.
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            not_found_detail="Entity not found",
        )
        relationship_window = relationship_read_model_window_for_entity(
            session,
            entity.id,
            limit=limit,
            offset=offset,
            as_of=valid_at,
            valid_from=valid_from,
            valid_to=valid_to,
            relationship_type=relationship_type,
        )
        relationships = relationship_window.rows
        window = relationship_window.meta()
        return {
            "entity_id": str(entity.id),
            "requested_id": str(entity_id),
            "redirect": redirected,
            "valid_at": valid_at,
            "valid_from": valid_from,
            "valid_to": valid_to,
            "relationships": relationships,
            "relationships_window": window,
        }
