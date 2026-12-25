"""Project-member management endpoints.

Reads take ``project.member.read`` and mutations take
``project.member.manage``. Non-admin callers get 404 to avoid leaking
the existence of projects they don't manage.

The list response synthesizes an ``owner=True`` row for the
project's owner even though ``project_members`` doesn't store it.
The owner row is read-only; ownership changes through project settings.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    hydrate_users_by_id,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User, belongs_to, member_ids
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.permissions import (
    PUBLIC_PROJECT_ROLES,
    MemberRoleMismatchError,
    UnknownProjectRoleError,
    add_member_with_role_id,
    get_role,
    list_members,
    public_project_role,
    remove_member,
    set_role_id,
    storage_project_role,
)
from backend.modules.permissions.role_definitions import (
    RoleNotAssignableError,
    assignable_roles,
    require_assignable_role,
    resolved_capabilities,
)
from backend.modules.permissions.role_lookup import key_for_role_id, role_row_for_key

router = APIRouter(prefix="/projects/{project_id}/members", tags=["project-members"])


class ProjectMemberOut(BaseModel):
    id: Optional[uuid.UUID] = None
    user_id: uuid.UUID
    email: Optional[str]
    display_name: Optional[str]
    role: str
    role_id: Optional[uuid.UUID] = None
    role_name: str
    # True for the synthetic owner row — the only "role=admin" that is
    # not backed by a project_members row and cannot be patched or
    # deleted via this API.
    is_owner: bool = False
    added_by: Optional[uuid.UUID] = None
    added_at: Optional[datetime] = None


class ProjectMemberListResponse(BaseModel):
    members: list[ProjectMemberOut]
    # Echo the canonical role list so the frontend dropdown stays in
    # sync with backend truth.
    roles: list[str]
    role_options: list["ProjectRoleOption"]


class ProjectRoleOption(BaseModel):
    id: uuid.UUID
    name: str
    builtin: bool


class ProjectMemberUserLookupOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: Optional[str]


class MemberAdd(BaseModel):
    user_id: uuid.UUID
    role: Optional[str] = None
    role_id: Optional[uuid.UUID] = None


class MemberPatch(BaseModel):
    role: Optional[str] = None
    role_id: Optional[uuid.UUID] = None


def _owner_row(project: Project, owner: Optional[User]) -> ProjectMemberOut:
    return ProjectMemberOut(
        id=None,
        user_id=project.owner_id,
        email=owner.email if owner else None,
        display_name=(owner.display_name or owner.email) if owner else None,
        role="admin",
        role_id=None,
        role_name="Admin",
        is_owner=True,
        added_by=None,
        added_at=project.created_at,
    )


def _member_row(
    row: ProjectMember, user: Optional[User], role: Optional[RoleDefinition] = None
) -> ProjectMemberOut:
    public_role = public_project_role(role.key if role else None)
    return ProjectMemberOut(
        id=row.id,
        user_id=row.user_id,
        email=user.email if user else None,
        display_name=(user.display_name or user.email) if user else None,
        role=public_role or (role.public_label if role else "member"),
        role_id=row.role_id,
        role_name=role.name if role else "Unknown role",
        is_owner=False,
        added_by=row.added_by,
        added_at=row.created_at,
    )


@router.get("", response_model=ProjectMemberListResponse)
def list_project_members(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectMemberListResponse:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.member.read")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = session.get(Project, project_id)
        # the capability gate already confirmed the project exists; this
        # guard is defensive — a concurrent delete between the two reads
        # would otherwise NPE on project.owner_id below.
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        rows = list_members(session, project_id)
        # The owner may also hold a membership row (e.g., self-added as
        # viewer). The synthetic owner row wins — suppress any duplicate
        # membership row for the owner_id so the UI doesn't render the
        # same user twice.
        member_rows = [r for r in rows if r.user_id != project.owner_id]
        user_ids = [project.owner_id, *[r.user_id for r in member_rows]]
        users = hydrate_users_by_id(session, user_ids)
        members = [_owner_row(project, users.get(project.owner_id))]
        role_rows = {
            role.id: role
            for role in session.scalars(
                select(RoleDefinition).where(
                    col(RoleDefinition.id).in_([r.role_id for r in member_rows])
                )
            )
        }
        options = assignable_roles(
            session,
            tenant_id=project.tenant_id,
            project_id=project_id,
            scope="project",
        )
        members.extend(
            _member_row(r, users.get(r.user_id), role_rows.get(r.role_id)) for r in member_rows
        )
        return ProjectMemberListResponse(
            members=members,
            roles=list(PUBLIC_PROJECT_ROLES),
            role_options=[
                ProjectRoleOption(id=role.id, name=role.name, builtin=role.builtin)
                for role in options
            ],
        )


@router.get("/user-lookup", response_model=list[ProjectMemberUserLookupOut])
def lookup_project_member_candidates(
    project_id: uuid.UUID,
    search: str = Query(min_length=1, max_length=120),
    limit: int = Query(default=8, ge=1, le=25),
    user: AuthUser = Depends(get_current_user),
) -> list[ProjectMemberUserLookupOut]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.member.read")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

        existing_user_ids = {
            project.owner_id,
            *[
                row.user_id
                for row in session.scalars(
                    select(ProjectMember).where(ProjectMember.project_id == project_id)
                )
            ],
        }
        pattern = f"%{search.strip().lower()}%"
        stmt = (
            select(User)
            .where(
                col(User.is_active).is_(True),
                or_(
                    func.lower(User.email).like(pattern),
                    func.lower(User.display_name).like(pattern),
                ),
            )
            .order_by(User.email)
            .limit(limit)
        )
        if project.tenant_id is not None:
            stmt = stmt.where(col(User.id).in_(member_ids(project.tenant_id)))
        else:
            stmt = stmt.where(col(User.tenant_id).is_(None))
        if existing_user_ids:
            stmt = stmt.where(col(User.id).notin_(existing_user_ids))

        return [
            ProjectMemberUserLookupOut(
                id=row.id,
                email=row.email,
                display_name=row.display_name or row.email,
            )
            for row in session.scalars(stmt)
        ]


@router.post("", response_model=ProjectMemberOut, status_code=status.HTTP_201_CREATED)
def add_project_member(
    project_id: uuid.UUID,
    body: MemberAdd,
    user: AuthUser = Depends(get_current_user),
) -> ProjectMemberOut:
    with get_session() as session:
        actor_authz = verify_project_capability(session, project_id, user, "project.member.manage")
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
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        if body.user_id == project.owner_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Project owner already has admin access implicitly.",
            )
        target = session.get(User, body.user_id)
        if (
            target is None
            or not target.is_active
            or not belongs_to(session, target, project.tenant_id)
        ):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        added_by_uuid = parse_actor(user)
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
                    detail="A member cannot be granted capabilities you do not hold.",
                )
            row = add_member_with_role_id(
                session,
                project_id=project_id,
                user_id=body.user_id,
                role_id=role.id,
                added_by=added_by_uuid,
            )
        except (UnknownProjectRoleError, RoleNotAssignableError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except MemberRoleMismatchError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        publish_and_persist(
            session,
            build_domain_event(
                verb="project.member.added",
                actor_id=added_by_uuid,
                project_id=project_id,
                payload={
                    "user_id": str(body.user_id),
                    "role": public_project_role(key_for_role_id(session, row.role_id)),
                    "role_id": str(row.role_id),
                    "role_name": role.name if role else None,
                },
            ),
        )
        session.commit()
        session.refresh(row)
        return _member_row(row, target, role)


@router.patch("/{user_id}", response_model=ProjectMemberOut)
def patch_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    body: MemberPatch,
    user: AuthUser = Depends(get_current_user),
) -> ProjectMemberOut:
    with get_session() as session:
        actor_authz = verify_project_capability(session, project_id, user, "project.member.manage")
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
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        if user_id == project.owner_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Owner role is implicit and cannot be changed via this endpoint.",
            )
        actor_id = parse_actor(user)
        # Capture old role BEFORE the update so we can audit the transition.
        # Reading it after set_role would see the new role thanks to the
        # SQLAlchemy identity map returning the same object.
        old_role = get_role(session, project_id=project_id, user_id=user_id)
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
                    detail="A member cannot be granted capabilities you do not hold.",
                )
            row = set_role_id(
                session,
                project_id=project_id,
                user_id=user_id,
                role_id=role.id,
            )
        except (UnknownProjectRoleError, RoleNotAssignableError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Membership not found"
            )
        new_role = key_for_role_id(session, row.role_id)
        if old_role != new_role:
            # Skip the no-op same-role PATCH — no state changed.
            publish_and_persist(
                session,
                build_domain_event(
                    verb="project.member.role_changed",
                    actor_id=actor_id,
                    project_id=project_id,
                    payload={
                        "user_id": str(user_id),
                        "old_role": public_project_role(old_role),
                        "new_role": public_project_role(new_role),
                        "new_role_id": str(row.role_id),
                        "new_role_name": role.name if role else None,
                    },
                ),
            )
        session.commit()
        session.refresh(row)
        target = session.get(User, user_id)
        return _member_row(row, target, role)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.member.manage")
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
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        if user_id == project.owner_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot remove the project owner from members.",
            )
        # Capture old role BEFORE the delete so the audit event records
        # what was revoked.
        old_role = get_role(session, project_id=project_id, user_id=user_id)
        removed = remove_member(session, project_id=project_id, user_id=user_id)
        if not removed:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Membership not found"
            )
        actor_id = parse_actor(user)
        publish_and_persist(
            session,
            build_domain_event(
                verb="project.member.removed",
                actor_id=actor_id,
                project_id=project_id,
                payload={
                    "user_id": str(user_id),
                    "role": public_project_role(old_role),
                },
            ),
        )
        session.commit()
