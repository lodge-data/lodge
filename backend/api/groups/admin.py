"""Admin-only group CRUD and membership routes."""

from __future__ import annotations

import uuid
from contextlib import nullcontext

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.admin_users.common import validate_explicit_tenant_assignment
from backend.api.auth.tenant_capabilities import (
    caller_tenant_capabilities,
    has_tenant_capability,
    is_administrator,
    require_tenant_capability,
)
from backend.api.deps import (
    get_session,
    get_tenant_visible_or_404,
    hydrate_users_by_id,
    parse_actor,
)
from backend.api.groups.schemas import (
    GroupCreate,
    GroupMemberAdd,
    GroupMemberOut,
    GroupOut,
    GroupProjectGrantOut,
    GroupTenantAssign,
)
from backend.api.groups.serializers import group_project_grant_to_out, group_to_out, member_to_out
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_user
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User, belongs_to, member_ids
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions.groups import (
    DuplicateGroupNameError,
    add_group_member,
    assign_group_tenant,
    create_group,
    delete_group,
    list_group_members,
    list_groups,
    remove_group_member,
)
from backend.modules.permissions.role_definitions import resolved_capabilities
from backend.modules.permissions.role_lookup import role_keys_for_ids
from backend.modules.tenants.limits import infer_single_active_tenant_id

router = APIRouter(tags=["groups"])


def require_membership_within_ceiling(session: Session, group: Group, actor: AuthUser) -> None:
    """Refuse adding a member when the group confers authority the actor lacks.

    Membership is a grant: the member inherits the tenant roles granted to the
    group and the project roles of its project grants. ``tenant.user.manage``
    alone must not let its holder join (or seat a colleague in) a group that
    carries more than they hold, or a narrow grant becomes a path to
    tenant_admin. Same ceiling the role API applies to a direct grant:
    tenant roles against the actor's tenant capabilities, each project grant
    against the actor's own authority in that project. Administrators hold
    every capability and pass.
    """
    from backend.modules.permissions.data_access.authority import (
        AuthorityRequired,
        require_holder_authority,
    )

    try:
        actor_uuid = uuid.UUID(actor.user_id)
    except (ValueError, TypeError):
        actor_uuid = None
    try:
        require_holder_authority(
            session,
            holder_kind="group",
            holder_id=group.id,
            actor_user_id=actor_uuid,
            actor_is_admin=is_administrator(actor),
        )
    except AuthorityRequired as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    if is_administrator(actor):
        return
    exceeded: set[str] = set()
    tenant_role_ids = session.exec(
        select(TenantRoleGrant.role_id).where(col(TenantRoleGrant.group_id) == group.id)
    ).all()
    held_in_tenant = caller_tenant_capabilities(actor)
    for role_id in tenant_role_ids:
        role = session.get(RoleDefinition, role_id)
        if role is not None:
            exceeded |= resolved_capabilities(role) - held_in_tenant
    for grant in session.exec(
        select(ProjectGroupMember).where(col(ProjectGroupMember.group_id) == group.id)
    ).all():
        role = session.get(RoleDefinition, grant.role_id)
        if role is None:
            continue
        authz = resolve_project_authz(session, grant.project_id, actor)
        held_in_project = authz.capabilities if authz is not None else frozenset()
        exceeded |= resolved_capabilities(role) - held_in_project
    if exceeded:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Adding a member to this group would grant authority you do not hold: "
                + ", ".join(sorted(exceeded))
            ),
        )


@router.get("/groups", response_model=list[GroupOut])
def list_all_groups(
    unassigned: bool = Query(
        default=False,
        description="System administrators only: list groups that belong to no organization.",
    ),
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.read")),
) -> list[GroupOut]:
    if unassigned and not is_system_admin_user(_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a system admin can list groups without an organization",
        )
    # Groups without an organization are invisible inside any organization's
    # scope; only an account-verified system administrator reads them, as
    # deployment-wide work.
    with (
        tenant_scope(None) if unassigned else nullcontext(),
        get_session() as session,
    ):
        groups = list_groups(session, tenant_id=None if unassigned else get_tenant_id())
        if not groups:
            return []
        group_ids = [group.id for group in groups]
        member_counts = {
            group_id: count
            for group_id, count in session.exec(
                select(col(GroupMember.group_id), func.count(col(GroupMember.id)))
                .where(col(GroupMember.group_id).in_(group_ids))
                .group_by(col(GroupMember.group_id))
            )
        }
        grant_counts = {
            group_id: count
            for group_id, count in session.exec(
                select(
                    col(ProjectGroupMember.group_id),
                    func.count(col(ProjectGroupMember.id)),
                )
                .where(col(ProjectGroupMember.group_id).in_(group_ids))
                .group_by(col(ProjectGroupMember.group_id))
            )
        }
        return [
            group_to_out(
                group,
                member_count=int(member_counts.get(group.id, 0)),
                project_grant_count=int(grant_counts.get(group.id, 0)),
            )
            for group in groups
        ]


def _group_tenant(session: Session, admin: AuthUser, requested: uuid.UUID | None) -> uuid.UUID:
    """The organization a new group belongs to; a group never lacks one.

    Groups grant project roles, and every project belongs to an organization,
    so a group without one could never be granted anywhere. A tenant
    administrator's groups land in their own organization. A system
    administrator names one, unless the deployment has exactly one.
    """
    ambient = get_tenant_id()
    if ambient is not None:
        if requested is not None and requested != ambient:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Groups are created in your own organization",
            )
        return ambient
    if requested is not None:
        validate_explicit_tenant_assignment(session, admin, requested)
        return requested
    inferred = infer_single_active_tenant_id(session)
    if inferred is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Choose the organization this group belongs to",
        )
    return inferred


@router.post("/groups", response_model=GroupOut, status_code=status.HTTP_201_CREATED)
def create_group_endpoint(
    body: GroupCreate,
    admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> GroupOut:
    with get_session() as session:
        tenant_id = _group_tenant(session, admin, body.tenant_id)
        try:
            row = create_group(
                session,
                name=body.name.strip(),
                description=(body.description.strip() if body.description else None) or None,
                created_by=parse_actor(admin),
                tenant_id=tenant_id,
            )
        except DuplicateGroupNameError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return group_to_out(row)


@router.put("/groups/{group_id}/tenant", response_model=GroupOut)
def assign_group_tenant_endpoint(
    group_id: uuid.UUID,
    body: GroupTenantAssign,
    admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> GroupOut:
    """Place a group created without an organization into one.

    Only a system administrator, and only while every member already belongs
    to that organization and the group holds no grants, so the move cannot
    carry access across organizations.
    """
    # The page always has an organization selected, so ask about the account,
    # not the request's scope.
    if not is_system_admin_user(admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a system admin can place a group in an organization",
        )
    # The group has no organization, so it is visible only outside one.
    with tenant_scope(None), get_session() as session:
        tenant = session.get(Tenant, body.tenant_id)
        if tenant is None or tenant.deleted_at is not None or tenant.status != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="tenant_id must reference an active tenant",
            )
        group = session.get(Group, group_id)
        if group is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")
        if group.tenant_id is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This group already belongs to an organization",
            )
        foreign_member = session.exec(
            select(GroupMember.id)
            .join(User, col(User.id) == col(GroupMember.user_id))
            .where(
                col(GroupMember.group_id) == group.id,
                col(User.id).notin_(member_ids(body.tenant_id)),
            )
            .limit(1)
        ).first()
        holds_grants = (
            session.exec(
                select(ProjectGroupMember.id)
                .where(col(ProjectGroupMember.group_id) == group.id)
                .limit(1)
            ).first()
            or session.exec(
                select(TenantRoleGrant.id).where(col(TenantRoleGrant.group_id) == group.id).limit(1)
            ).first()
        )
        if foreign_member is not None or holds_grants is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Remove members from other organizations and the group's grants first",
            )
        try:
            assign_group_tenant(session, group, body.tenant_id)
        except DuplicateGroupNameError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        member_count = session.exec(
            select(func.count(col(GroupMember.id))).where(col(GroupMember.group_id) == group.id)
        ).one()
        session.commit()
        session.refresh(group)
        return group_to_out(group, member_count=int(member_count))


@router.delete("/groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group_endpoint(
    group_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> None:
    with get_session() as session:
        deleted = delete_group(session, group_id, tenant_id=get_tenant_id())
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Group not found",
            )
        session.commit()


@router.get("/groups/{group_id}/members", response_model=list[GroupMemberOut])
def list_group_members_endpoint(
    group_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.read")),
) -> list[GroupMemberOut]:
    with get_session() as session:
        get_tenant_visible_or_404(session, Group, group_id, "Group not found")
        rows = list_group_members(session, group_id)
        users = hydrate_users_by_id(session, [row.user_id for row in rows])
        return [member_to_out(row, users.get(row.user_id)) for row in rows]


@router.post(
    "/groups/{group_id}/members",
    response_model=GroupMemberOut,
    status_code=status.HTTP_201_CREATED,
)
def add_group_member_endpoint(
    group_id: uuid.UUID,
    body: GroupMemberAdd,
    admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> GroupMemberOut:
    with get_session() as session:
        group = get_tenant_visible_or_404(session, Group, group_id, "Group not found")
        target = session.get(User, body.user_id)
        if target is None or not target.is_active:
            raise HTTPException(404, "User not found")
        if not belongs_to(session, target, group.tenant_id):
            if get_tenant_id() is None:
                raise HTTPException(400, "This user belongs to another organization.")
            raise HTTPException(404, "User not found")
        require_membership_within_ceiling(session, group, admin)
        row = add_group_member(
            session,
            group_id=group_id,
            user_id=body.user_id,
            added_by=parse_actor(admin),
            tenant_id=group.tenant_id,
        )
        session.commit()
        session.refresh(row)
        return member_to_out(row, target)


@router.delete(
    "/groups/{group_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_group_member_endpoint(
    group_id: uuid.UUID,
    user_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.user.manage")),
) -> None:
    with get_session() as session:
        get_tenant_visible_or_404(session, Group, group_id, "Group not found")
        removed = remove_group_member(session, group_id=group_id, user_id=user_id)
        if not removed:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Group member not found",
            )
        session.commit()


@router.get(
    "/groups/{group_id}/project-grants",
    response_model=list[GroupProjectGrantOut],
)
def list_group_project_grants_endpoint(
    group_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("tenant.user.read")),
) -> list[GroupProjectGrantOut]:
    with get_session() as session:
        get_tenant_visible_or_404(session, Group, group_id, "Group not found")
        rows = list(
            session.scalars(
                select(ProjectGroupMember)
                .where(ProjectGroupMember.group_id == group_id)
                .order_by(
                    col(ProjectGroupMember.created_at).desc(),
                    col(ProjectGroupMember.id),
                )
            )
        )
        project_ids = [row.project_id for row in rows]
        names: dict[uuid.UUID, str] = {}
        if project_ids:
            for project in session.scalars(select(Project).where(col(Project.id).in_(project_ids))):
                names[project.id] = project.name
        role_keys = role_keys_for_ids(session, [row.role_id for row in rows])
        role_names = {
            role.id: role.name
            for role in session.scalars(
                select(RoleDefinition).where(
                    col(RoleDefinition.id).in_({row.role_id for row in rows})
                )
            )
        }
        # Mirror the POST/DELETE /projects/{id}/group-grants gate (project
        # authority) plus the tenant capability the group routes require.
        holds_tenant_manage = has_tenant_capability(admin, "tenant.user.manage")
        manageable: dict[uuid.UUID, bool] = {}
        for project_id in {row.project_id for row in rows}:
            authz = (
                resolve_project_authz(session, project_id, admin) if holds_tenant_manage else None
            )
            manageable[project_id] = authz is not None and authz.can("project.group.grant")
        return [
            group_project_grant_to_out(
                row,
                names.get(row.project_id),
                role_keys.get(row.role_id),
                role_name=role_names.get(row.role_id),
                can_manage=manageable[row.project_id],
            )
            for row in rows
        ]


__all__ = [
    "add_group_member_endpoint",
    "create_group_endpoint",
    "delete_group_endpoint",
    "list_all_groups",
    "list_group_members_endpoint",
    "list_group_project_grants_endpoint",
    "remove_group_member_endpoint",
    "router",
]
