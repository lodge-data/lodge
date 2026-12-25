"""Tenant administration for built-in and custom role definitions."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import (
    caller_tenant_capabilities,
    require_tenant_capability,
)
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import CAPABILITY_CATALOG, KNOWN_CAPABILITIES
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.access.role_definitions import RoleDefinition
from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions as roles
from backend.modules.permissions import role_deletion
from backend.modules.permissions.role_definitions import (
    RoleCeilingError,
    RoleInUseError,
    RoleNotAssignableError,
    UnknownCapabilityError,
)
from backend.modules.permissions.tenant_clause import tenant_clause
from backend.modules.permissions.tenant_roles import (
    TenantRolePrincipalError,
    grant_tenant_role,
    list_tenant_grants,
    revoke_tenant_role,
)

router = APIRouter(prefix="/admin/roles", tags=["admin", "roles"])


class RoleCreate(BaseModel):
    model_config = {"extra": "forbid"}

    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=512)
    scope: str = "project"
    project_id: Optional[uuid.UUID] = None
    capabilities: list[str]


class RoleUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=512)
    capabilities: Optional[list[str]] = None


class TenantRoleGrantBody(BaseModel):
    model_config = {"extra": "forbid"}

    user_id: Optional[uuid.UUID] = None
    group_id: Optional[uuid.UUID] = None


def _actor_capabilities(user: AuthUser) -> frozenset[str]:
    return KNOWN_CAPABILITIES if user.is_admin else caller_tenant_capabilities(user)


def _require_project_in_tenant(project_id: uuid.UUID | None) -> None:
    if project_id is None:
        return
    with get_session() as session:
        exists = session.scalars(
            select(Project.id).where(
                col(Project.id) == project_id,
                tenant_clause(Project.tenant_id, get_tenant_id()),
            )
        ).first()
    if exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, IntegrityError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A role with that key already exists in this scope.",
        )
    if isinstance(exc, RoleInUseError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, RoleCeilingError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (RoleNotAssignableError, UnknownCapabilityError, ValueError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Role operation failed",
    )


def _read(role) -> dict[str, Any]:
    return roles.to_read_model(role).model_dump(mode="json")


@router.get("")
def list_role_definitions(
    scope: str = Query(default="project"),
    project_id: Optional[uuid.UUID] = Query(default=None),
    _reader: AuthUser = Depends(require_tenant_capability("tenant.user.read")),
) -> dict[str, Any]:
    _require_project_in_tenant(project_id)
    with get_session() as session:
        if project_id is None:
            rows = list(
                session.scalars(
                    select(RoleDefinition)
                    .where(
                        tenant_clause(RoleDefinition.tenant_id, get_tenant_id()),
                        col(RoleDefinition.scope) == scope,
                    )
                    .order_by(
                        col(RoleDefinition.builtin).desc(),
                        col(RoleDefinition.name),
                    )
                )
            )
        else:
            rows = roles.assignable_roles(
                session,
                tenant_id=get_tenant_id(),
                project_id=project_id,
                scope=scope,
            )
        return {
            "roles": [_read(row) for row in rows],
            "projects": [
                {"id": str(project.id), "name": project.name}
                for project in session.scalars(
                    select(Project)
                    .where(tenant_clause(Project.tenant_id, get_tenant_id()))
                    .order_by(col(Project.name))
                )
            ],
            "capabilities": [
                {
                    "name": spec.name,
                    "domain": spec.domain,
                    "description": spec.description,
                    "grade": spec.grade,
                    "scope": spec.scope,
                    # Reserved capabilities cannot go in a custom role. They
                    # are listed so a built-in role that carries one shows
                    # its whole definition; the editor never offers them.
                    "reserved": spec.reserved,
                }
                for spec in CAPABILITY_CATALOG
                if scope == "tenant" or spec.scope == "project"
            ],
        }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_role_definition(
    body: RoleCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> dict[str, Any]:
    _require_project_in_tenant(body.project_id)
    try:
        with get_session() as session:
            row = roles.create_role(
                session,
                tenant_id=get_tenant_id(),
                key=body.key,
                name=body.name,
                description=body.description,
                scope=body.scope,
                project_id=body.project_id,
                capabilities=body.capabilities,
                actor_capabilities=_actor_capabilities(user),
                created_by=parse_actor(user),
            )
            record_event(
                session=session,
                event_type="access.role.created",
                actor=user,
                target_type="role_definition",
                target_id=str(row.id),
                details={
                    "key": row.key,
                    "scope": row.scope,
                    "project_id": str(row.project_id) if row.project_id else None,
                },
                required=True,
            )
            session.commit()
            session.refresh(row)
            return _read(row)
    except (
        IntegrityError,
        RoleCeilingError,
        RoleNotAssignableError,
        UnknownCapabilityError,
        ValueError,
    ) as exc:
        raise _translate(exc) from exc


@router.patch("/{role_id}")
def update_role_definition(
    role_id: uuid.UUID,
    body: RoleUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> dict[str, Any]:
    try:
        with get_session() as session:
            row = roles.update_role(
                session,
                role_id,
                tenant_id=get_tenant_id(),
                actor_capabilities=_actor_capabilities(user),
                **body.model_dump(exclude_unset=True),
            )
            if row is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
            record_event(
                session=session,
                event_type="access.role.updated",
                actor=user,
                target_type="role_definition",
                target_id=str(row.id),
                details={"changed_fields": sorted(body.model_dump(exclude_unset=True))},
                required=True,
            )
            session.commit()
            session.refresh(row)
            return _read(row)
    except (RoleCeilingError, RoleNotAssignableError, UnknownCapabilityError, ValueError) as exc:
        raise _translate(exc) from exc


@router.delete("/{role_id}")
def delete_role_definition(
    role_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> dict[str, bool]:
    try:
        with get_session() as session:
            removed = role_deletion.delete_role(session, role_id, tenant_id=get_tenant_id())
            if not removed:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
            record_event(
                session=session,
                event_type="access.role.deleted",
                actor=user,
                target_type="role_definition",
                target_id=str(role_id),
                required=True,
            )
            session.commit()
            return {"removed": True}
    except (RoleInUseError, RoleNotAssignableError) as exc:
        raise _translate(exc) from exc


@router.get("/{role_id}/grants")
def list_role_grants(
    role_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("tenant.user.read")),
) -> dict[str, Any]:
    with get_session() as session:
        role = roles.get_role(session, role_id, tenant_id=get_tenant_id())
        if role is None or role.project_id is not None or role.scope != "tenant":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
        return {
            "grants": [
                {
                    "id": str(row.id),
                    "user_id": str(row.user_id) if row.user_id else None,
                    "group_id": str(row.group_id) if row.group_id else None,
                }
                for row in list_tenant_grants(session, tenant_id=get_tenant_id())
                if row.role_id == role_id
            ]
        }


@router.post("/{role_id}/grants", status_code=status.HTTP_201_CREATED)
def create_role_grant(
    role_id: uuid.UUID,
    body: TenantRoleGrantBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> dict[str, Any]:
    try:
        with get_session() as session:
            role = roles.get_role(session, role_id, tenant_id=get_tenant_id())
            if role is None:
                raise TenantRolePrincipalError(f"Role {role_id} does not exist in this tenant.")
            exceeded = roles.resolved_capabilities(role) - _actor_capabilities(user)
            if exceeded:
                raise RoleCeilingError(frozenset(exceeded))
            from backend.api.auth.tenant_capabilities import is_administrator
            from backend.modules.permissions.data_access.authority import (
                AuthorityRequired,
                require_holder_authority,
            )

            try:
                require_holder_authority(
                    session,
                    holder_kind="role",
                    holder_id=role_id,
                    actor_user_id=parse_actor(user),
                    actor_is_admin=is_administrator(user),
                )
            except AuthorityRequired as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
                ) from exc
            row = grant_tenant_role(
                session,
                tenant_id=get_tenant_id(),
                role_id=role_id,
                user_id=body.user_id,
                group_id=body.group_id,
                principal_kind="user",
                added_by=parse_actor(user),
            )
            record_event(
                session=session,
                event_type="access.role.granted",
                actor=user,
                target_type="role_definition",
                target_id=str(role_id),
                details={
                    "user_id": str(body.user_id) if body.user_id else None,
                    "group_id": str(body.group_id) if body.group_id else None,
                },
                required=True,
            )
            session.commit()
            return {
                "id": str(row.id),
                "user_id": str(row.user_id) if row.user_id else None,
                "group_id": str(row.group_id) if row.group_id else None,
            }
    except (TenantRolePrincipalError, RoleCeilingError) as exc:
        raise _translate(exc) from exc


@router.delete("/{role_id}/grants")
def delete_role_grant(
    role_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = Query(default=None),
    group_id: Optional[uuid.UUID] = Query(default=None),
    user: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> dict[str, bool]:
    try:
        with get_session() as session:
            removed = revoke_tenant_role(
                session,
                tenant_id=get_tenant_id(),
                role_id=role_id,
                user_id=user_id,
                group_id=group_id,
            )
            if not removed:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grant not found")
            record_event(
                session=session,
                event_type="access.role.revoked",
                actor=user,
                target_type="role_definition",
                target_id=str(role_id),
                details={
                    "user_id": str(user_id) if user_id else None,
                    "group_id": str(group_id) if group_id else None,
                },
                required=True,
            )
            session.commit()
            return {"removed": True}
    except TenantRolePrincipalError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
