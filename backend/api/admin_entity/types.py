"""Admin CRUD for project-scoped entity types."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.admin_entity.type_dependents import ACKNOWLEDGE_DESCRIPTION, dependents_conflict
from backend.api.admin_entity.type_schemas import (
    EntityTypeCreate,
    EntityTypeRead,
    EntityTypeUpdate,
    GeoPlacementPageRead,
)
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.entity_type_definitions import (
    EntityTypeDefinition,
)
from backend.modules.ontology import (
    DuplicateNameError,
    InvalidPropertyError,
    create_type_definition,
    delete_type_definition,
    deprecate_type_definition,
    get_type_definition,
    list_type_definitions,
    undeprecate_type_definition,
    update_type_definition,
)
from backend.modules.ontology.foreign_inbound import TypeDependentsError
from backend.modules.ontology.geo import (
    GeoBindingNotDeclaredError,
    GeoPlacementTooLargeError,
    place_type_definition_page,
)
from backend.modules.ontology.operations import list_operation_types

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/entity-types", tags=["admin", "ontology"])


def _verify_owner(
    row: Optional[EntityTypeDefinition],
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID | None = None,
) -> EntityTypeDefinition:
    """Confirm a fetched row belongs to the requesting tenant.

    Returns 404 (not 403) on mismatch — surfacing "this type
    exists but isn't yours" would let an admin of tenant A
    enumerate tenant B's UUIDs. The 404 keeps existence opaque
    while still distinguishing 'never created' from 'wrong
    tenant' through the same response shape.
    """
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="entity type not found")
    if project_id is not None and row.project_id != project_id:
        raise HTTPException(status_code=404, detail="entity type not found")
    return row


def _operation_type_summary(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description,
        "target_entity_type": row.target_entity_type,
        "parameter_schema": row.parameter_schema,
        "allowed_source_states": row.allowed_source_states,
        "resulting_state": row.resulting_state,
        "approval_policy": row.approval_policy,
        "side_effect_kind": row.side_effect_kind,
        "execution_adapter": row.execution_adapter,
        "adapter_config": row.adapter_config,
        "effect_schema": row.effect_schema,
        "status": row.status,
    }


def _to_read(
    row: EntityTypeDefinition,
    *,
    operation_types: list[Any] | None = None,
) -> EntityTypeRead:
    return EntityTypeRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        name=row.name,
        display_name=row.display_name,
        description=row.description,
        properties=row.properties,
        operational_config=row.operational_config or {},
        geo_binding=row.geo_binding or {},
        geo_track_binding=row.geo_track_binding or {},
        time_binding=row.time_binding or {},
        operation_types=[
            _operation_type_summary(operation_type) for operation_type in (operation_types or [])
        ],
        type_aliases=list(row.type_aliases or []),
        stratum=row.stratum,
        parent_type=row.parent_type,
        icon=row.icon,
        color=row.color,
        summary_card=row.summary_card or {},
        avatar_property=row.avatar_property,
        deprecated_at=row.deprecated_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
    )


@router.get("", response_model=list[EntityTypeRead])
def list_(
    project_id: uuid.UUID = Query(),
    include_operations: bool = Query(default=True),
    include_deprecated: bool = Query(
        default=False,
        description=(
            "Include soft-deprecated types in the response. UIs "
            "default false to keep retired types out of the "
            "type-picker; admin governance views opt in."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> list[EntityTypeRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        tenant_id = project.tenant_id
        rows = list_type_definitions(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            include_deprecated=include_deprecated,
        )
        operation_types_by_target: dict[str, list[Any]] = {}
        if include_operations:
            for operation_type in list_operation_types(
                session,
                project_id=project.id,
                tenant_id=tenant_id,
                include_archived=include_deprecated,
            ):
                operation_types_by_target.setdefault(
                    operation_type.target_entity_type,
                    [],
                ).append(operation_type)
        return [
            _to_read(r, operation_types=operation_types_by_target.get(r.name, [])) for r in rows
        ]


@router.post("", response_model=EntityTypeRead, status_code=status.HTTP_201_CREATED)
def create(
    body: EntityTypeCreate,
    user: AuthUser = Depends(get_current_user),
) -> EntityTypeRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.schema.write")
        project = verify_project_access(session, body.project_id, user)
        tenant_id = project.tenant_id
        try:
            row = create_type_definition(
                session,
                tenant_id=tenant_id,
                project_id=project.id,
                name=body.name,
                display_name=body.display_name,
                description=body.description,
                properties=body.properties,
                operational_config=body.operational_config,
                geo_binding=body.geo_binding,
                geo_track_binding=body.geo_track_binding,
                time_binding=body.time_binding,
                defer_geo_placement=body.defer_geo_placement,
                type_aliases=body.type_aliases,
                stratum=body.stratum,
                parent_type=body.parent_type,
                icon=body.icon,
                color=body.color,
                created_by=actor_id,
            )
        except InvalidPropertyError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except DuplicateNameError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except GeoPlacementTooLargeError as exc:
            # The whole type write rolls back. Committing a binding whose
            # entities are silently unplaced would leave an empty map with no
            # error to point at, which is exactly what the inline limit
            # exists to prevent.
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.get("/{type_id}", response_model=EntityTypeRead)
def get_one(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> EntityTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        row = _verify_owner(get_type_definition(session, type_id), scoped_tenant_id, project_id)
        operation_types = list_operation_types(
            session,
            project_id=project.id,
            tenant_id=scoped_tenant_id,
            target_entity_type=row.name,
        )
        return _to_read(row, operation_types=operation_types)


@router.patch("/{type_id}", response_model=EntityTypeRead)
def update(
    type_id: uuid.UUID,
    body: EntityTypeUpdate,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> EntityTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        # Tenant-ownership check BEFORE the update — running the
        # service helper without verifying ownership would let an
        # admin of tenant A mutate tenant B's row.
        _verify_owner(get_type_definition(session, type_id), scoped_tenant_id, project_id)
        try:
            row = update_type_definition(
                session,
                type_id=type_id,
                display_name=body.display_name,
                description=body.description,
                properties=body.properties,
                operational_config=body.operational_config,
                geo_binding=body.geo_binding,
                geo_track_binding=body.geo_track_binding,
                time_binding=body.time_binding,
                defer_geo_placement=body.defer_geo_placement,
                type_aliases=body.type_aliases,
                stratum=body.stratum,
                parent_type=body.parent_type,
                icon=body.icon,
                color=body.color,
                summary_card=body.summary_card,
                avatar_property=body.avatar_property,
                clear_fields=set(body.clear_fields),
            )
        except InvalidPropertyError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except GeoPlacementTooLargeError as exc:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=str(exc),
            ) from exc
        # Verified to exist above; if it's gone now it's a
        # tx-isolation race. Raise (not assert) so ``python -O``
        # can't strip the guard.
        if row is None:
            raise HTTPException(status_code=404, detail="entity type not found")
        session.commit()
        session.refresh(row)
        operation_types = list_operation_types(
            session,
            project_id=project.id,
            tenant_id=scoped_tenant_id,
            target_entity_type=row.name,
        )
        return _to_read(row, operation_types=operation_types)


@router.post("/{type_id}/place-geometry", response_model=GeoPlacementPageRead)
def place_geometry(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    cursor: Optional[uuid.UUID] = Query(
        default=None,
        description="``next_cursor`` from the previous call; omit for the first.",
    ),
    user: AuthUser = Depends(get_current_user),
) -> GeoPlacementPageRead:
    """Place one bounded slice of a geo-bound type's entities.

    The route for a type too large to place inside the type write, which is
    refused with 413. Each call commits its own slice and returns the cursor for
    the next, so a pass over hundreds of thousands of entities never holds one
    long transaction. Callers repeat until ``done``.

    Slice size is server-controlled: a client cannot ask for a bigger one, so no
    request can be made to hold a transaction open for an arbitrary span.

    Placement is an upsert keyed on the entity, so re-sending a cursor that was
    already applied is a no-op rather than a corruption -- a client that loses
    its place may restart from the beginning and pay only the work.
    """

    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        # Same ownership check, and for the same reason, as the update route:
        # this writes rows derived from the type, so an admin of tenant A must
        # not reach tenant B's definition.
        row = _verify_owner(get_type_definition(session, type_id), scoped_tenant_id, project_id)
        try:
            page = place_type_definition_page(
                session, row=row, project_id=project.id, after_id=cursor
            )
        except GeoBindingNotDeclaredError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        session.commit()
        return GeoPlacementPageRead(
            entity_type=row.name,
            placed=page.placed,
            changed=page.changed,
            next_cursor=page.next_after_id,
            done=page.done,
        )


@router.post("/{type_id}/deprecate", response_model=EntityTypeRead)
def deprecate(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    acknowledge_dependents: bool = Query(default=False, description=ACKNOWLEDGE_DESCRIPTION),
    user: AuthUser = Depends(get_current_user),
) -> EntityTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        _verify_owner(get_type_definition(session, type_id), scoped_tenant_id, project_id)
        try:
            row = deprecate_type_definition(
                session, type_id, acknowledge_dependents=acknowledge_dependents
            )
        except TypeDependentsError as exc:
            raise dependents_conflict(exc) from exc
        assert row is not None
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.post("/{type_id}/undeprecate", response_model=EntityTypeRead)
def undeprecate(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> EntityTypeRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        _verify_owner(get_type_definition(session, type_id), scoped_tenant_id, project_id)
        row = undeprecate_type_definition(session, type_id)
        assert row is not None
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.delete("/{type_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(
    type_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    acknowledge_dependents: bool = Query(default=False, description=ACKNOWLEDGE_DESCRIPTION),
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Hard delete. The endpoint trusts the operator's intent —
    deprecation is the right tool when the type has been used.
    Use DELETE only when the type was created in error."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.write")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        _verify_owner(get_type_definition(session, type_id), scoped_tenant_id, project_id)
        try:
            deleted = delete_type_definition(
                session, type_id, acknowledge_dependents=acknowledge_dependents
            )
        except TypeDependentsError as exc:
            raise dependents_conflict(exc) from exc
        # _verify_owner already confirmed existence; a False
        # return now means a tx-isolation race. Raise (not
        # assert) so ``python -O`` can't strip the guard.
        if not deleted:
            raise HTTPException(status_code=404, detail="entity type not found")
        session.commit()
