"""Group grant routes, gated on the project govern capabilities."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    assert_row_tenant_visible,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.groups.schemas import (
    GrantUpsert,
    ProjectGrantRoleOption,
    ProjectGroupGrantListResponse,
    ProjectGroupGrantOut,
)
from backend.api.groups.serializers import grant_to_out
from backend.core.auth.base import AuthUser
from backend.models.access.groups import Group
from backend.models.access.role_definitions import RoleDefinition
from backend.models.projects.projects import Project
from backend.modules.permissions import (
    PUBLIC_PROJECT_ROLES,
    UnknownProjectRoleError,
    storage_project_role,
)
from backend.modules.permissions.groups import (
    grant_group_role_id,
    list_project_group_grants,
    revoke_group_role,
)
from backend.modules.permissions.role_definitions import (
    RoleNotAssignableError,
    assignable_roles,
    require_assignable_role,
    resolved_capabilities,
)
from backend.modules.permissions.role_lookup import role_row_for_key

router = APIRouter(tags=["groups"])


@router.get(
    "/projects/{project_id}/group-grants",
    response_model=ProjectGroupGrantListResponse,
)
def list_project_group_grants_endpoint(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectGroupGrantListResponse:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.member.read")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = list_project_group_grants(session, project_id)
        group_ids = [row.group_id for row in rows]
        names: dict[uuid.UUID, str] = {}
        if group_ids:
            stmt = select(Group).where(col(Group.id).in_(group_ids))
            for group in session.scalars(stmt).all():
                names[group.id] = group.name
        role_rows = {
            role.id: role
            for role in session.scalars(
                select(RoleDefinition).where(
                    col(RoleDefinition.id).in_([row.role_id for row in rows])
                )
            )
        }
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        options = assignable_roles(
            session,
            tenant_id=project.tenant_id,
            project_id=project_id,
            scope="project",
        )
        return ProjectGroupGrantListResponse(
            grants=[
                grant_to_out(row, names.get(row.group_id), role_rows.get(row.role_id))
                for row in rows
            ],
            roles=list(PUBLIC_PROJECT_ROLES),
            role_options=[
                ProjectGrantRoleOption(id=role.id, name=role.name, builtin=role.builtin)
                for role in options
            ],
        )


@router.post(
    "/projects/{project_id}/group-grants",
    response_model=ProjectGroupGrantOut,
)
def upsert_project_group_grant(
    project_id: uuid.UUID,
    body: GrantUpsert,
    user: AuthUser = Depends(get_current_user),
) -> ProjectGroupGrantOut:
    with get_session() as session:
        actor_authz = verify_project_capability(session, project_id, user, "project.group.grant")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        group = session.get(Group, body.group_id)
        if group is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Group not found",
            )
        assert_row_tenant_visible(group.tenant_id, detail="Group not found")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        if body.role_id is None and body.role is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="role_id is required",
            )
        try:
            if body.role_id is not None:
                role = require_assignable_role(
                    session,
                    body.role_id,
                    tenant_id=project.tenant_id,
                    project_id=project_id,
                    scope="project",
                )
            else:
                assert body.role is not None
                storage_role = storage_project_role(body.role)
                if storage_role is None:
                    raise UnknownProjectRoleError(f"Unknown role {body.role!r}")
                role = role_row_for_key(
                    session,
                    key=storage_role,
                    tenant_id=project.tenant_id,
                    project_id=project_id,
                )
            exceeded = resolved_capabilities(role) - actor_authz.capabilities
            if exceeded:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="A group cannot be granted capabilities you do not hold.",
                )
            row = grant_group_role_id(
                session,
                project_id=project_id,
                group_id=body.group_id,
                role_id=role.id,
                added_by=parse_actor(user),
            )
        except (UnknownProjectRoleError, RoleNotAssignableError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        session.commit()
        session.refresh(row)
        return grant_to_out(row, group.name, role)


@router.delete(
    "/projects/{project_id}/group-grants/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_project_group_grant(
    project_id: uuid.UUID,
    group_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.group.grant")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        removed = revoke_group_role(session, project_id=project_id, group_id=group_id)
        if not removed:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grant not found",
            )
        session.commit()


__all__ = [
    "list_project_group_grants_endpoint",
    "revoke_project_group_grant",
    "router",
    "upsert_project_group_grant",
]
