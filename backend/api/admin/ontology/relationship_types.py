"""Admin CRUD for project-scoped relationship types."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITIES,
    RelationshipTypeDefinition,
)
from backend.modules.ontology import (
    DuplicateNameError,
    InvalidInferencePolicyError,
    InvalidPropertyError,
    UnknownCardinalityError,
    UnknownEntityTypeError,
    create_relationship_type,
    delete_relationship_type,
    deprecate_relationship_type,
    get_relationship_type,
    list_relationship_types,
    undeprecate_relationship_type,
    update_relationship_type,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/relationship-types", tags=["admin", "ontology"])


class RelationshipTypeCreate(BaseModel):
    project_id: uuid.UUID = Field(
        description="Project that owns this ontology relationship type.",
    )
    name: str = Field(
        max_length=64,
        description=(
            "Stable identifier — lowercase letters, digits, "
            "underscores; first char a letter (e.g. 'works_at')."
        ),
    )
    display_name: str = Field(max_length=128)
    description: Optional[str] = Field(default=None, max_length=2048)
    from_entity_type: str = Field(
        max_length=64,
        description=("Name of an entity type in the same project's library, or '*' for any type."),
    )
    to_entity_type: str = Field(max_length=64)
    from_type_project_id: Optional[uuid.UUID] = Field(
        default=None,
        description=(
            "Project that owns the source entity type, when it is not this project. "
            "It must be a project of the same organization that you can read."
        ),
    )
    to_type_project_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Project that owns the target entity type, when it is not this project.",
    )
    identifies_same_entity: bool = Field(
        default=False,
        description="Resolver matches of this type identify the same person or object.",
    )
    cardinality: str = Field(
        description=f"One of {sorted(CARDINALITIES)!r}.",
    )
    properties: list[dict[str, Any]] = Field(default_factory=list)
    predicate_aliases: Optional[list[str]] = None
    qualifier_discriminators: Optional[list[str]] = Field(default=None, max_length=32)
    inference_enabled: bool = False
    inference_policy: dict[str, Any] = Field(default_factory=dict)


class RelationshipTypeUpdate(BaseModel):
    """Partial update — ``None`` = "don't touch". Cannot rotate
    ``name`` / scope columns (scope-immutable)."""

    display_name: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=2048)
    from_entity_type: Optional[str] = Field(default=None, max_length=64)
    to_entity_type: Optional[str] = Field(default=None, max_length=64)
    cardinality: Optional[str] = None
    properties: Optional[list[dict[str, Any]]] = None
    predicate_aliases: Optional[list[str]] = None
    qualifier_discriminators: Optional[list[str]] = Field(default=None, max_length=32)
    inference_enabled: Optional[bool] = None
    inference_policy: Optional[dict[str, Any]] = None


class RelationshipTypeRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: Optional[uuid.UUID]
    name: str
    display_name: str
    description: Optional[str]
    from_entity_type: str
    to_entity_type: str
    from_type_project_id: Optional[uuid.UUID] = None
    to_type_project_id: Optional[uuid.UUID] = None
    identifies_same_entity: bool
    cardinality: str
    properties: list[dict[str, Any]]
    predicate_aliases: list[str]
    qualifier_discriminators: list[str]
    inference_enabled: bool
    inference_policy: dict[str, Any]
    deprecated_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    created_by: Optional[uuid.UUID]


def _to_read(row: RelationshipTypeDefinition) -> RelationshipTypeRead:
    return RelationshipTypeRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        name=row.name,
        display_name=row.display_name,
        description=row.description,
        from_entity_type=row.from_entity_type,
        to_entity_type=row.to_entity_type,
        from_type_project_id=row.from_type_project_id,
        to_type_project_id=row.to_type_project_id,
        cardinality=row.cardinality,
        identifies_same_entity=row.identifies_same_entity,
        properties=row.properties,
        predicate_aliases=list(row.predicate_aliases or []),
        qualifier_discriminators=list(row.qualifier_discriminators or []),
        inference_enabled=row.inference_enabled,
        inference_policy=row.inference_policy,
        deprecated_at=row.deprecated_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
    )


def _verify_owner(
    row: Optional[RelationshipTypeDefinition],
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID | None = None,
) -> RelationshipTypeDefinition:
    """Confirm a fetched row belongs to the requesting tenant.
    404 (not 403) on mismatch keeps existence opaque from a
    probing admin — same pattern as the entity type
    library."""
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="relationship type not found")
    if project_id is not None and row.project_id != project_id:
        raise HTTPException(status_code=404, detail="relationship type not found")
    return row


@router.get("", response_model=list[RelationshipTypeRead])
def list_(
    project_id: uuid.UUID = Query(),
    include_deprecated: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[RelationshipTypeRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        tenant_id = project.tenant_id
        rows = list_relationship_types(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            include_deprecated=include_deprecated,
        )
        return [_to_read(r) for r in rows]


@router.post(
    "",
    response_model=RelationshipTypeRead,
    status_code=status.HTTP_201_CREATED,
)
def create(
    body: RelationshipTypeCreate,
    user: AuthUser = Depends(get_current_user),
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
) -> RelationshipTypeRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, "ontology.relationship_type.write"
        )
        project = verify_project_access(session, body.project_id, user)
        tenant_id = project.tenant_id
        for side_project in (body.from_type_project_id, body.to_type_project_id):
            if side_project is not None and side_project != body.project_id:
                # Naming another project's types needs the right to read its schema.
                verify_project_capability(session, side_project, user, "ontology.schema.read")
        if body.identifies_same_entity:
            from backend.modules.ontology.cross_project_resolution.access import (
                require_initiator_capabilities,
            )

            if body.to_type_project_id is None:
                raise HTTPException(422, detail="Choose a target project for identity resolution.")
            require_initiator_capabilities(
                session,
                user=user,
                source_project_id=project.id,
                target_project_id=body.to_type_project_id,
            )
        try:
            row = create_relationship_type(
                session,
                tenant_id=tenant_id,
                project_id=project.id,
                name=body.name,
                display_name=body.display_name,
                description=body.description,
                from_entity_type=body.from_entity_type,
                to_entity_type=body.to_entity_type,
                from_type_project_id=body.from_type_project_id,
                to_type_project_id=body.to_type_project_id,
                cardinality=body.cardinality,
                identifies_same_entity=body.identifies_same_entity,
                properties=body.properties,
                predicate_aliases=body.predicate_aliases,
                qualifier_discriminators=body.qualifier_discriminators,
                inference_enabled=body.inference_enabled,
                inference_policy=body.inference_policy,
                created_by=actor_id,
            )
        except (
            InvalidInferencePolicyError,
            InvalidPropertyError,
            UnknownCardinalityError,
            UnknownEntityTypeError,
        ) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except DuplicateNameError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.get("/{type_id}", response_model=RelationshipTypeRead)
def get_one(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> RelationshipTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        row = _verify_owner(
            get_relationship_type(session, type_id),
            scoped_tenant_id,
            project_id,
        )
        return _to_read(row)


@router.patch("/{type_id}", response_model=RelationshipTypeRead)
def update(
    type_id: uuid.UUID,
    body: RelationshipTypeUpdate,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> RelationshipTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.relationship_type.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        _verify_owner(get_relationship_type(session, type_id), scoped_tenant_id, project_id)
        try:
            row = update_relationship_type(
                session,
                type_id=type_id,
                display_name=body.display_name,
                description=body.description,
                from_entity_type=body.from_entity_type,
                to_entity_type=body.to_entity_type,
                cardinality=body.cardinality,
                properties=body.properties,
                predicate_aliases=body.predicate_aliases,
                qualifier_discriminators=body.qualifier_discriminators,
                inference_enabled=body.inference_enabled,
                inference_policy=body.inference_policy,
            )
        except (
            InvalidInferencePolicyError,
            InvalidPropertyError,
            UnknownCardinalityError,
            UnknownEntityTypeError,
        ) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        if row is None:
            raise HTTPException(
                status_code=404,
                detail="relationship type not found",
            )
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.post("/{type_id}/deprecate", response_model=RelationshipTypeRead)
def deprecate(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> RelationshipTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.relationship_type.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        _verify_owner(get_relationship_type(session, type_id), scoped_tenant_id, project_id)
        row = deprecate_relationship_type(session, type_id)
        if row is None:
            raise HTTPException(
                status_code=404,
                detail="relationship type not found",
            )
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.post("/{type_id}/undeprecate", response_model=RelationshipTypeRead)
def undeprecate(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> RelationshipTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.relationship_type.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        _verify_owner(get_relationship_type(session, type_id), scoped_tenant_id, project_id)
        row = undeprecate_relationship_type(session, type_id)
        if row is None:
            raise HTTPException(
                status_code=404,
                detail="relationship type not found",
            )
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.delete("/{type_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> None:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.relationship_type.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        _verify_owner(get_relationship_type(session, type_id), scoped_tenant_id, project_id)
        deleted = delete_relationship_type(session, type_id)
        if not deleted:
            raise HTTPException(
                status_code=404,
                detail="relationship type not found",
            )
        session.commit()
