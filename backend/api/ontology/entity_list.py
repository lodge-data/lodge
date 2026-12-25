"""Paged world-entity listing for ontology browsers and custom apps."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_hydration import EntityView, hydrate_entity_rows
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_schemas import EntityRow
from backend.api.response_docs import documented_list
from backend.core.auth.base import AuthUser
from backend.modules.ontology.entity_visibility_ids import active_entity_ids_for_project
from backend.modules.ontology.property_filters import parse_property_filters
from backend.modules.ontology.read_model_entities import project_tenant_id

router = APIRouter()


@router.get("/entities", response_model=documented_list(EntityRow))
def list_entities(
    request: Request,
    project_id: uuid.UUID = Query(...),
    entity_type: Optional[str] = Query(default=None),
    source_document_id: Optional[uuid.UUID] = Query(default=None),
    prop: list[str] = Query(default=[]),
    limit: int = Query(default=50, ge=1, le=201),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    include_all: bool = Query(default=False),
    view: EntityView = Query(default="full"),
    user: AuthUser = Depends(get_current_user),
) -> list[dict[str, Any]]:
    """List a bounded page of world entities with stored avatar URLs.

    Only records the caller can read are listed. The summary view omits profiles,
    merged aggregates, properties, aliases, sources, and context. Directory
    and picker surfaces should use it to avoid fetching detail they do not
    render; the full view remains the compatibility default. Apps that need
    ordering, projection, keyset paging or totals use ``/entities/page``.
    """

    try:
        property_filters = parse_property_filters(prop)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        try:
            ids = active_entity_ids_for_project(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                entity_type=entity_type,
                source_document_id=source_document_id,
                property_filters=property_filters,
                limit=limit,
                offset=offset,
                world_only=not include_all,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        rows = hydrate_entity_rows(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=ids,
            view=view,
            fields=(),
        )
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_entities",
            asset_id=project_id,
            details={"entity_count": len(rows)},
        )
        return rows


__all__ = ["router"]
