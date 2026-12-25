"""Response mappers for group routes."""

from __future__ import annotations

from typing import Optional

from backend.api.groups.schemas import (
    GroupMemberOut,
    GroupOut,
    GroupProjectGrantOut,
    ProjectGroupGrantOut,
)
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.modules.permissions import public_project_role


def group_to_out(
    row: Group,
    *,
    member_count: int = 0,
    project_grant_count: int = 0,
) -> GroupOut:
    return GroupOut(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        description=row.description,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        member_count=member_count,
        project_grant_count=project_grant_count,
    )


def member_to_out(row: GroupMember, user: Optional[User]) -> GroupMemberOut:
    return GroupMemberOut(
        id=row.id,
        user_id=row.user_id,
        email=user.email if user else None,
        display_name=(user.display_name or user.email) if user else None,
        added_by=row.added_by,
        added_at=row.created_at,
    )


def grant_to_out(
    row: ProjectGroupMember, group_name: Optional[str], role: Optional[RoleDefinition] = None
) -> ProjectGroupGrantOut:
    public_role = public_project_role(role.key if role else None)
    return ProjectGroupGrantOut(
        id=row.id,
        group_id=row.group_id,
        group_name=group_name,
        role=public_role or (role.public_label if role else "member"),
        role_id=row.role_id,
        role_name=role.name if role else "Unknown role",
        added_by=row.added_by,
        added_at=row.created_at,
    )


def group_project_grant_to_out(
    row: ProjectGroupMember,
    project_name: Optional[str],
    role_key: Optional[str] = None,
    *,
    role_name: Optional[str] = None,
    can_manage: bool,
) -> GroupProjectGrantOut:
    return GroupProjectGrantOut(
        id=row.id,
        project_id=row.project_id,
        project_name=project_name,
        role=public_project_role(role_key) or "member",
        role_id=row.role_id,
        role_name=role_name,
        added_by=row.added_by,
        added_at=row.created_at,
        can_manage=can_manage,
    )


__all__ = [
    "grant_to_out",
    "group_project_grant_to_out",
    "group_to_out",
    "member_to_out",
]
