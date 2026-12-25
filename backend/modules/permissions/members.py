"""Project-member CRUD + lookup helpers.

The roles are ordered by privilege (``viewer < editor < admin``). A
user's effective role is the max of:

- Their ``project_members`` row (if any)
- Implicit admin if they own the project (checked in the middleware
  layer — not here — so this module stays focused on row state).

``add_member`` rejects a duplicate (project, user) pair with a plain
``IntegrityError``-style upsert path: callers use ``set_role`` to
change an existing membership, ``add_member`` to create one. A
redundant add (same user, same role) is a no-op that returns the
existing row — idempotent grants from the UI don't error.

A membership's tenant is its project's tenant (the model stamps it at insert).
``tenant_id=None`` therefore means "the project's tenant", not "rows whose tenant
is NULL": a NULL-only lookup never finds a membership in a tenant project, which
left every direct member of one with no access. An explicit ``tenant_id`` still
matches exactly that tenant.
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from sqlmodel import Session, col, select

from backend.core.authz.memo import invalidate_project_authz
from backend.models.projects.members import PROJECT_ROLES, ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import key_for_role_id, role_row_for_key
from backend.modules.permissions.tenant_clause import tenant_clause

ProjectRole = Literal["viewer", "editor", "admin"]


class UnknownProjectRoleError(ValueError):
    """Raised when a caller supplies a role string outside ``PROJECT_ROLES``."""


class MemberRoleMismatchError(ValueError):
    """Raised by :func:`add_member` when a membership already exists with a
    different role. Use :func:`set_role` to change an existing grant. This
    exists so a caller can't silently under- or over-privilege a user by
    calling ``add_member`` with the wrong role and ignoring the return
    value."""


def _require_known_role(role: str) -> None:
    """Grants by NAME are still limited to the three built-in keys.

    The grant tables can now reference any role row, but this check means the
    name-taking compatibility door does not grant a custom one. API callers that
    select a role definition use :func:`add_member_with_role_id` after the role's
    tenant and project scope has been validated.

    :func:`add_member_with_role_id` is the row-taking door and does NOT go through
    here, because its caller already holds a reviewed row rather than a name.
    """
    if role not in PROJECT_ROLES:
        raise UnknownProjectRoleError(f"Unknown role {role!r}. Valid: {', '.join(PROJECT_ROLES)}")


def membership_tenant(
    session: Session, project_id: uuid.UUID, tenant_id: Optional[uuid.UUID]
) -> Optional[uuid.UUID]:
    """The tenant a membership on ``project_id`` carries: the caller's explicit
    tenant, else the project's own (NULL for a legacy pre-tenant project)."""
    if tenant_id is not None:
        return tenant_id
    project = session.get(Project, project_id)
    return project.tenant_id if project is not None else None


def _scoped(
    session: Session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> Optional[ProjectMember]:
    stmt = select(ProjectMember).where(
        ProjectMember.project_id == project_id,
        ProjectMember.user_id == user_id,
        tenant_clause(ProjectMember.tenant_id, membership_tenant(session, project_id, tenant_id)),
    )
    return session.scalars(stmt).first()


def add_member(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    added_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> ProjectMember:
    """Grant ``user_id`` the given ``role`` on ``project_id``.

    Idempotent for same-role re-adds — a second call with an identical
    role returns the existing row unchanged. Adding with a DIFFERENT
    role raises :class:`MemberRoleMismatchError` so the caller can't
    silently under-privilege a user by ignoring the return value; use
    :func:`set_role` to change an existing grant. Unknown roles raise
    :class:`UnknownProjectRoleError`.
    """
    _require_known_role(role)
    tenant_id = membership_tenant(session, project_id, tenant_id)
    # The caller still names a role; the row points at one. Resolving here is
    # what kept `role_id` from reaching every caller of add_member.
    role_row = role_row_for_key(session, key=role, tenant_id=tenant_id, project_id=project_id)
    return add_member_with_role_id(
        session,
        project_id=project_id,
        user_id=user_id,
        role_id=role_row.id,
        added_by=added_by,
        tenant_id=tenant_id,
    )


def add_member_with_role_id(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    role_id: uuid.UUID,
    added_by: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> ProjectMember:
    """Grant an EXACT role row, for callers that already hold one.

    :func:`add_member` is the name-taking front door and resolves down to this.
    A caller that already has a ``role_id`` must not round-trip it through the
    name: resolution depends on tenant and project, and a project-scoped role
    shadows the tenant-wide one of the same key, so NAME -> ROW can legitimately
    land on a different row than the one the caller started with.

    The access-request approval path is exactly that caller. The request records
    which role was asked for and an admin approved *that row*; granting whatever
    the same key resolves to at approval time would be granting something nobody
    reviewed. Identical today, because a built-in's capabilities are computed
    from its key, and wrong the moment a tenant customizes one.
    """
    tenant_id = membership_tenant(session, project_id, tenant_id)
    existing = _scoped(session, project_id, user_id, tenant_id)
    if existing is not None:
        if existing.role_id != role_id:
            held = key_for_role_id(session, existing.role_id)
            raise MemberRoleMismatchError(
                f"User {user_id} already has role {held!r} on project "
                f"{project_id}; use set_role() to change it."
            )
        return existing
    row = ProjectMember(
        project_id=project_id,
        user_id=user_id,
        role_id=role_id,
        added_by=added_by,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def set_role(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[ProjectMember]:
    """Update the role on an existing membership. Returns ``None``
    when no matching row exists. Unknown roles raise
    :class:`UnknownProjectRoleError` before the lookup runs."""
    _require_known_role(role)
    tenant_id = membership_tenant(session, project_id, tenant_id)
    role_row = role_row_for_key(session, key=role, tenant_id=tenant_id, project_id=project_id)
    return set_role_id(
        session,
        project_id=project_id,
        user_id=user_id,
        role_id=role_row.id,
        tenant_id=tenant_id,
    )


def set_role_id(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    role_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[ProjectMember]:
    """Update a membership to an already validated role definition."""
    row = _scoped(session, project_id, user_id, tenant_id)
    if row is None:
        return None
    if row.role_id == role_id:
        return row
    row.role_id = role_id
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def remove_member(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> bool:
    """Delete the membership. Returns True when a row was removed,
    False when no matching membership existed."""
    row = _scoped(session, project_id, user_id, tenant_id)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    invalidate_project_authz()
    return True


def member_row(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[ProjectMember]:
    """The membership ROW, or ``None``.

    The resolver wants the row rather than the role name: the row carries
    ``role_id``, and resolving capabilities from the role definition is what lets
    a tenant-authored role mean what it says. Going via :func:`get_role` would
    narrow it to a name first and lose exactly that.
    """
    return _scoped(session, project_id, user_id, tenant_id)


def get_role(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> Optional[str]:
    """Return the user's role on the project, or ``None`` when no
    membership row exists. Does NOT consult ``projects.owner_id`` —
    middleware layers that need the effective role must check
    ownership separately."""
    row = _scoped(session, project_id, user_id, tenant_id)
    return key_for_role_id(session, row.role_id) if row is not None else None


def is_member(
    session: Session,
    *,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> bool:
    """True when the user has any membership row on the project."""
    return _scoped(session, project_id, user_id, tenant_id) is not None


def list_members(
    session: Session,
    project_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[ProjectMember]:
    """All memberships on a project, stable-ordered by created_at then id."""
    stmt = (
        select(ProjectMember)
        .where(
            ProjectMember.project_id == project_id,
            tenant_clause(
                ProjectMember.tenant_id, membership_tenant(session, project_id, tenant_id)
            ),
        )
        .order_by(ProjectMember.created_at, ProjectMember.id)
    )
    return list(session.scalars(stmt))


def projects_for_user(
    session: Session,
    user_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[ProjectMember]:
    """All of a user's memberships across projects, stable-ordered.

    With no ``tenant_id``, each membership must carry its own project's tenant;
    with one, only memberships in that tenant.
    """
    stmt = select(ProjectMember).where(ProjectMember.user_id == user_id)
    if tenant_id is None:
        stmt = stmt.join(Project, col(Project.id) == col(ProjectMember.project_id)).where(
            col(ProjectMember.tenant_id).is_not_distinct_from(col(Project.tenant_id))
        )
    else:
        stmt = stmt.where(ProjectMember.tenant_id == tenant_id)
    stmt = stmt.order_by(ProjectMember.project_id, ProjectMember.created_at)
    return list(session.scalars(stmt))
