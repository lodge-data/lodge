"""Admin endpoints for ontology rename + backfill.

Three POST routes — each takes the rename inputs in the body
(rather than path) so the old name doesn't end up logged in
access-log URLs:

  POST /admin/ontology/migration/entity-type-rename
  POST /admin/ontology/migration/relationship-type-rename
  POST /admin/ontology/migration/entity-type-property-rename

Project scope is explicit on each request. Cross-project attempts
surface as 404 (anti-enumeration, matching the rest of the ontology
surface).
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology import (
    EntityCountTooLargeError,
    InvalidNameError,
    NameCollisionError,
    PropertyNotFoundError,
    RenameReport,
    TypeNotFoundError,
    rename_entity_type,
    rename_entity_type_property,
    rename_relationship_type,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/ontology/migration",
    tags=["admin", "ontology"],
)


class TypeRenameRequest(BaseModel):
    project_id: uuid.UUID
    old_name: str = Field(max_length=64)
    new_name: str = Field(max_length=64)


class PropertyRenameRequest(BaseModel):
    project_id: uuid.UUID
    type_name: str = Field(max_length=64)
    old_property: str = Field(max_length=64)
    new_property: str = Field(max_length=64)


class RenameReportResponse(BaseModel):
    """Wire shape for :class:`RenameReport`. Plain ints; admin
    UI sums these into a single "X rows updated" toast."""

    entities_updated: int
    relationships_updated: int
    relationship_endpoints_updated: int
    resolution_contracts_updated: int
    project_schemas_updated: int


def _to_response(report: RenameReport) -> RenameReportResponse:
    return RenameReportResponse(
        entities_updated=report.entities_updated,
        relationships_updated=report.relationships_updated,
        relationship_endpoints_updated=report.relationship_endpoints_updated,
        resolution_contracts_updated=report.resolution_contracts_updated,
        project_schemas_updated=report.project_schemas_updated,
    )


def _map_errors(exc: Exception) -> HTTPException:
    """Map domain errors to HTTP statuses. Centralized so the
    three endpoints share an error contract — admin UIs can
    distinguish 404 (source missing) from 409 (collision) from
    422 (bad input shape)."""
    if isinstance(exc, (InvalidNameError, EntityCountTooLargeError)):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        )
    if isinstance(exc, (TypeNotFoundError, PropertyNotFoundError)):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    if isinstance(exc, NameCollisionError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="rename failed",
    )


@router.post(
    "/entity-type-rename",
    response_model=RenameReportResponse,
)
def rename_entity_type_endpoint(
    body: TypeRenameRequest,
    user: AuthUser = Depends(get_current_user),
) -> RenameReportResponse:
    """Rename an entity type and backfill all dependent rows.

    Atomic: if any backfill step fails, the whole operation
    rolls back and the type definition retains its old name.
    """
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.schema.write")
        project = verify_project_access(session, body.project_id, user)
        try:
            report = rename_entity_type(
                session,
                tenant_id=project.tenant_id or tenant_id,
                project_id=project.id,
                old_name=body.old_name,
                new_name=body.new_name,
            )
        except (
            InvalidNameError,
            TypeNotFoundError,
            NameCollisionError,
        ) as exc:
            session.rollback()
            raise _map_errors(exc) from exc
        session.commit()
        return _to_response(report)


@router.post(
    "/relationship-type-rename",
    response_model=RenameReportResponse,
)
def rename_relationship_type_endpoint(
    body: TypeRenameRequest,
    user: AuthUser = Depends(get_current_user),
) -> RenameReportResponse:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, "ontology.relationship_type.write"
        )
        project = verify_project_access(session, body.project_id, user)
        try:
            report = rename_relationship_type(
                session,
                tenant_id=project.tenant_id or tenant_id,
                project_id=project.id,
                old_name=body.old_name,
                new_name=body.new_name,
            )
        except (
            InvalidNameError,
            TypeNotFoundError,
            NameCollisionError,
        ) as exc:
            session.rollback()
            raise _map_errors(exc) from exc
        session.commit()
        return _to_response(report)


@router.post(
    "/entity-type-property-rename",
    response_model=RenameReportResponse,
)
def rename_entity_type_property_endpoint(
    body: PropertyRenameRequest,
    user: AuthUser = Depends(get_current_user),
) -> RenameReportResponse:
    """Rename a property on an entity type and migrate every
    matching JSONB key on entities of that type."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.schema.write")
        project = verify_project_access(session, body.project_id, user)
        try:
            report = rename_entity_type_property(
                session,
                tenant_id=project.tenant_id or tenant_id,
                project_id=project.id,
                type_name=body.type_name,
                old_property=body.old_property,
                new_property=body.new_property,
            )
        except (
            InvalidNameError,
            TypeNotFoundError,
            PropertyNotFoundError,
            NameCollisionError,
            EntityCountTooLargeError,
        ) as exc:
            session.rollback()
            raise _map_errors(exc) from exc
        session.commit()
        return _to_response(report)


__all__ = ["router"]
