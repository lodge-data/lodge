"""Group + group-membership + project-group-grant helpers.

Three related tables (see :mod:`backend.models.access.groups`) with simple
CRUD-style helpers. The important function for authorization is
:func:`group_grants_for_user_on_project`, which folds every group grant the
user inherits into one capability set, role-id set and label; the project
authorization resolver reads it alongside the direct ``project_members`` row.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import strongest_builtin_role_of
from backend.core.authz.memo import invalidate_project_authz
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.projects.members import PROJECT_ROLES
from backend.modules.permissions.members import UnknownProjectRoleError, membership_tenant
from backend.modules.permissions.role_definitions import resolved_capabilities
from backend.modules.permissions.role_lookup import role_row_for_key


class DuplicateGroupNameError(ValueError):
    """Raised when a caller tries to create a group whose name already
    exists in the tenant. The DB-level UniqueConstraint would reject
    the INSERT anyway — this surface catches it before the round trip
    so the API layer can return a clean 409."""


def _existing_group_by_name(
    session: Session, name: str, tenant_id: Optional[uuid.UUID]
) -> Optional[Group]:
    stmt = select(Group).where(
        Group.name == name,
        col(Group.tenant_id).is_(None) if tenant_id is None else Group.tenant_id == tenant_id,
    )
    return session.scalars(stmt).first()


def create_group(
    session: Session,
    *,
    name: str,
    description: Optional[str] = None,
    created_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> Group:
    """Create a new group. Raises :class:`DuplicateGroupNameError`
    when the (tenant, name) pair is already taken."""
    if _existing_group_by_name(session, name, tenant_id) is not None:
        raise DuplicateGroupNameError(f"Group named {name!r} already exists")
    row = Group(
        name=name,
        description=description,
        created_by=created_by,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def assign_group_tenant(session: Session, group: Group, tenant_id: uuid.UUID) -> Group:
    """Move a group that has no organization, and its memberships, into one.

    Raises :class:`DuplicateGroupNameError` when that organization already
    has a group with this name. Callers verify the members already belong
    there and that the group holds no grants.
    """
    if _existing_group_by_name(session, group.name, tenant_id) is not None:
        raise DuplicateGroupNameError(f"Group named {group.name!r} already exists")
    group.tenant_id = tenant_id
    session.add(group)
    for membership in session.scalars(select(GroupMember).where(GroupMember.group_id == group.id)):
        membership.tenant_id = tenant_id
        session.add(membership)
    session.flush()
    invalidate_project_authz()
    return group


def delete_group(
    session: Session,
    group_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> bool:
    """Remove a group. Returns True when a row was deleted. Group
    members + project grants cascade via ON DELETE CASCADE."""
    stmt = select(Group).where(
        Group.id == group_id,
        col(Group.tenant_id).is_(None) if tenant_id is None else Group.tenant_id == tenant_id,
    )
    row = session.scalars(stmt).first()
    if row is None:
        return False
    session.delete(row)
    session.flush()
    invalidate_project_authz()
    return True


def list_groups(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[Group]:
    stmt = (
        select(Group)
        .where(
            col(Group.tenant_id).is_(None) if tenant_id is None else Group.tenant_id == tenant_id,
        )
        .order_by(Group.name)
    )
    return list(session.scalars(stmt))


def add_group_member(
    session: Session,
    *,
    group_id: uuid.UUID,
    user_id: uuid.UUID,
    added_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> GroupMember:
    """Idempotent — re-adding an existing (group, user) returns the
    existing row."""
    stmt = select(GroupMember).where(
        GroupMember.group_id == group_id,
        GroupMember.user_id == user_id,
    )
    existing = session.scalars(stmt).first()
    if existing is not None:
        return existing
    row = GroupMember(
        group_id=group_id,
        user_id=user_id,
        added_by=added_by,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def remove_group_member(
    session: Session,
    *,
    group_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    stmt = select(GroupMember).where(
        GroupMember.group_id == group_id,
        GroupMember.user_id == user_id,
    )
    row = session.scalars(stmt).first()
    if row is None:
        return False
    session.delete(row)
    session.flush()
    invalidate_project_authz()
    return True


def list_group_members(session: Session, group_id: uuid.UUID) -> list[GroupMember]:
    stmt = (
        select(GroupMember)
        .where(GroupMember.group_id == group_id)
        .order_by(GroupMember.created_at, GroupMember.id)
    )
    return list(session.scalars(stmt))


def groups_for_user(
    session: Session,
    user_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Return every group_id the user belongs to."""
    stmt = select(GroupMember.group_id).where(GroupMember.user_id == user_id)
    return list(session.scalars(stmt))


def grant_group_role(
    session: Session,
    *,
    project_id: uuid.UUID,
    group_id: uuid.UUID,
    role: str,
    added_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> ProjectGroupMember:
    """Upsert a project-group grant. Same-role is a no-op, different
    role updates in place. Unknown role raises
    :class:`UnknownProjectRoleError`."""
    if role not in PROJECT_ROLES:
        raise UnknownProjectRoleError(f"Unknown role {role!r}. Valid: {', '.join(PROJECT_ROLES)}")
    tenant_id = membership_tenant(session, project_id, tenant_id)
    role_row = role_row_for_key(session, key=role, tenant_id=tenant_id, project_id=project_id)
    return grant_group_role_id(
        session,
        project_id=project_id,
        group_id=group_id,
        role_id=role_row.id,
        added_by=added_by,
        tenant_id=tenant_id,
    )


def grant_group_role_id(
    session: Session,
    *,
    project_id: uuid.UUID,
    group_id: uuid.UUID,
    role_id: uuid.UUID,
    added_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> ProjectGroupMember:
    """Upsert a group grant to an already validated role definition."""
    stmt = select(ProjectGroupMember).where(
        ProjectGroupMember.project_id == project_id,
        ProjectGroupMember.group_id == group_id,
    )
    existing = session.scalars(stmt).first()
    if existing is not None:
        if existing.role_id != role_id:
            existing.role_id = role_id
            session.add(existing)
            session.flush()
            invalidate_project_authz()
        return existing
    row = ProjectGroupMember(
        project_id=project_id,
        group_id=group_id,
        role_id=role_id,
        added_by=added_by,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def revoke_group_role(
    session: Session,
    *,
    project_id: uuid.UUID,
    group_id: uuid.UUID,
) -> bool:
    stmt = select(ProjectGroupMember).where(
        ProjectGroupMember.project_id == project_id,
        ProjectGroupMember.group_id == group_id,
    )
    row = session.scalars(stmt).first()
    if row is None:
        return False
    session.delete(row)
    session.flush()
    invalidate_project_authz()
    return True


def list_project_group_grants(session: Session, project_id: uuid.UUID) -> list[ProjectGroupMember]:
    stmt = (
        select(ProjectGroupMember)
        .where(ProjectGroupMember.project_id == project_id)
        .order_by(ProjectGroupMember.created_at, ProjectGroupMember.id)
    )
    return list(session.scalars(stmt))


@dataclass(frozen=True)
class GroupGrants:
    """What a user inherits on a project through group grants, from one query."""

    #: The UNION of the granted roles' capabilities, never "the strongest role".
    capabilities: frozenset[str]
    #: Every concrete role id granted, including one whose row the caller cannot read.
    role_ids: frozenset[uuid.UUID]
    #: The strongest role name, for labels; ``None`` when the grants confer nothing.
    strongest_role: Optional[str]


def group_grants_for_user_on_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
) -> GroupGrants:
    """Capabilities, role ids and label of every group grant, in one query.

    Capabilities combine by UNION. Two groups can grant roles whose capability
    sets are disjoint -- one custom role for reading restricted fields, another
    for approving operations -- and there is no strongest among them. Union is
    what a grant model means; the strongest NAME is kept only as a label.

    The role row is outer-joined, so ``role_ids`` holds every granted id exactly
    as :func:`group_role_ids_for_user_on_project` does, while capabilities and the
    label come only from role rows that resolve.
    """
    stmt = (
        select(ProjectGroupMember.role_id, RoleDefinition)
        .select_from(ProjectGroupMember)
        .join(GroupMember, GroupMember.group_id == ProjectGroupMember.group_id)
        .outerjoin(RoleDefinition, RoleDefinition.id == ProjectGroupMember.role_id)
        .where(
            ProjectGroupMember.project_id == project_id,
            GroupMember.user_id == user_id,
        )
    )
    return _collect_group_grants(session, stmt)


def group_grants_for_groups_on_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    group_ids: Iterable[uuid.UUID],
) -> GroupGrants:
    """What membership of ``group_ids`` would grant in the project, combined the same way.

    Used for a hypothetical person viewed as a member of these groups, who has
    no membership rows of their own.
    """
    wanted = list(group_ids)
    if not wanted:
        return GroupGrants(capabilities=frozenset(), role_ids=frozenset(), strongest_role=None)
    stmt = (
        select(ProjectGroupMember.role_id, RoleDefinition)
        .select_from(ProjectGroupMember)
        .outerjoin(RoleDefinition, RoleDefinition.id == ProjectGroupMember.role_id)
        .where(
            ProjectGroupMember.project_id == project_id,
            col(ProjectGroupMember.group_id).in_(wanted),
        )
    )
    return _collect_group_grants(session, stmt)


def _collect_group_grants(session: Session, stmt: Any) -> GroupGrants:
    role_ids: set[uuid.UUID] = set()
    capabilities: set[str] = set()
    keys: set[str] = set()
    for role_id, role in session.execute(stmt).all():
        role_ids.add(role_id)
        if role is not None:
            capabilities |= resolved_capabilities(role)
            keys.add(role.key)
    return GroupGrants(
        capabilities=frozenset(capabilities),
        role_ids=frozenset(role_ids),
        strongest_role=strongest_builtin_role_of(sorted(keys)) if capabilities else None,
    )


def group_role_ids_for_user_on_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
) -> frozenset[uuid.UUID]:
    """Every concrete project role the user inherits through a group."""

    stmt = (
        select(ProjectGroupMember.role_id)
        .join(GroupMember, GroupMember.group_id == ProjectGroupMember.group_id)
        .where(
            ProjectGroupMember.project_id == project_id,
            GroupMember.user_id == user_id,
        )
        .distinct()
    )
    return frozenset(session.scalars(stmt).all())
