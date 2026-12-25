"""Tenant-wide role grants: the revocable replacement for ``users.is_admin``.

``is_admin`` conflated two populations: system operators, who administer the
deployment, and tenant administrators, who administer their own organization. A
grant here carries the second kind of authority, so an operator can give someone
user management without also giving them security configuration.

System operators are deliberately not represented here. Their authority stays
with ``is_system_admin_request`` (``is_admin`` and no tenant, ambient or
otherwise), which is the cross-tenant boundary and must not become a row anyone
inside a tenant can grant.

Service accounts cannot hold a tenant role. Their principal id lives in
``service_accounts``, a disjoint UUID space from ``users.id``, so the FK already
refuses it; :func:`grant_tenant_role` says so explicitly rather than leaving it
to a foreign-key error, and :func:`resolve_tenant_capabilities` returns an empty
set for them.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, Literal, Optional

if TYPE_CHECKING:  # pragma: no cover - annotation only
    # Imported for the annotation only. A runtime import here registers
    # extra SQLModel metadata as a side effect of importing this module,
    # which changed drop ordering in a session-scoped test fixture.
    from backend.models.access.users import User

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.core.authz.memo import invalidate_project_authz
from backend.models.access.groups import Group, GroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.modules.permissions.role_definitions import resolved_capabilities
from backend.modules.permissions.tenant_clause import tenant_clause


class TenantRolePrincipalError(ValueError):
    """Raised when the principal cannot hold a tenant role."""


def _require_one_principal(user_id: Optional[uuid.UUID], group_id: Optional[uuid.UUID]) -> None:
    if (user_id is None) == (group_id is None):
        raise TenantRolePrincipalError("Exactly one of user_id or group_id is required.")


def _principal_clause(
    user_id: Optional[uuid.UUID], group_id: Optional[uuid.UUID]
) -> tuple[sa.ColumnElement[bool], sa.ColumnElement[bool]]:
    """Match exactly the row for this principal, with the other column NULL.

    Both halves are needed: matching only ``user_id`` would also match a group
    grant that happens to carry the same role.
    """
    return (
        col(TenantRoleGrant.user_id) == user_id
        if user_id is not None
        else col(TenantRoleGrant.user_id).is_(None),
        col(TenantRoleGrant.group_id) == group_id
        if group_id is not None
        else col(TenantRoleGrant.group_id).is_(None),
    )


TENANT_ADMIN_ROLE_IS_THE_ADMIN_SETTING = (
    "The Tenant admin role follows each account's administrator setting. Make "
    "someone an administrator from the Users page instead of granting the role."
)


def _refuse_administrator_role(role: RoleDefinition) -> None:
    """The built-in ``tenant_admin`` grant is a mirror of ``users.is_admin``.

    ``sync_tenant_admin_grant`` is its only writer. A grant made here would be
    an administrator the account does not show as one; for a user the next sync
    silently revokes it, for a group nothing ever does. Revoking one here would
    leave ``is_admin`` set with the grant gone. Both directions go through the
    administrator setting instead.
    """
    from backend.core.authz.builtin_roles import BUILTIN_TENANT_ROLE_KEY

    if role.builtin and role.scope == "tenant" and role.key == BUILTIN_TENANT_ROLE_KEY:
        raise TenantRolePrincipalError(TENANT_ADMIN_ROLE_IS_THE_ADMIN_SETTING)


def grant_tenant_role(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    role_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    group_id: Optional[uuid.UUID] = None,
    principal_kind: Literal["user", "service_account"],
    added_by: Optional[uuid.UUID] = None,
) -> TenantRoleGrant:
    """Grant a tenant-wide role to exactly one user or one group.

    Idempotent: re-granting the same (principal, role) returns the existing row.
    """
    _require_one_principal(user_id, group_id)
    if principal_kind != "user":
        raise TenantRolePrincipalError(
            f"A {principal_kind} principal cannot hold a tenant role; only user accounts can."
        )

    role = session.get(RoleDefinition, role_id)
    if role is None or role.tenant_id != tenant_id:
        raise TenantRolePrincipalError(f"Role {role_id} does not exist in this tenant.")
    if role.project_id is not None:
        raise TenantRolePrincipalError(
            f"Role {role_id} is scoped to a single project and cannot be granted tenant-wide."
        )
    # A custom project-scoped role granted tenant-wide would apply across the
    # tenant with no membership row anywhere. Built-ins are the deliberate
    # exception: migration 0439 seeds the built-in `admin` tenant-wide, which is
    # how existing tenant administrators keep their authority.
    if not role.builtin and role.scope != "tenant":
        raise TenantRolePrincipalError(
            f"Role {role_id} has scope {role.scope!r}; only a tenant-scoped role or a "
            "built-in role may be granted tenant-wide."
        )
    _refuse_administrator_role(role)
    # The principal must belong to this tenant. Both FKs are global, so without
    # this a tenant-A administrator could hand A's capabilities to a tenant-B
    # user or, worse, to a B group whose every member would inherit them.
    if user_id is not None:
        # Imported HERE, not at module scope. The TYPE_CHECKING block above keeps
        # `User` out of this module's import graph on purpose -- a runtime import
        # there registers extra SQLModel metadata and changed drop ordering in a
        # session-scoped fixture -- but this is a runtime use, not an annotation,
        # so the name has to actually exist. It did not, and every
        # `grant_tenant_role(user_id=...)` raised NameError before reaching the
        # cross-tenant check this block exists to perform.
        from backend.models.access.users import User, belongs_to

        user = session.get(User, user_id)
        if user is None or not belongs_to(session, user, tenant_id):
            raise TenantRolePrincipalError(f"User {user_id} does not belong to this tenant.")
    if group_id is not None:
        group = session.get(Group, group_id)
        if group is None or group.tenant_id != tenant_id:
            raise TenantRolePrincipalError(f"Group {group_id} does not belong to this tenant.")

    existing = session.scalars(
        select(TenantRoleGrant).where(
            tenant_clause(TenantRoleGrant.tenant_id, tenant_id),
            col(TenantRoleGrant.role_id) == role_id,
            *_principal_clause(user_id, group_id),
        )
    ).first()
    if existing is not None:
        return existing

    row = TenantRoleGrant(
        tenant_id=tenant_id,
        user_id=user_id,
        group_id=group_id,
        role_id=role_id,
        added_by=added_by,
    )
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def revoke_tenant_role(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    role_id: uuid.UUID,
    user_id: Optional[uuid.UUID] = None,
    group_id: Optional[uuid.UUID] = None,
) -> bool:
    """Remove a tenant-wide grant. True when a row was removed."""
    _require_one_principal(user_id, group_id)
    role = session.get(RoleDefinition, role_id)
    if role is not None:
        _refuse_administrator_role(role)
    row = session.scalars(
        select(TenantRoleGrant).where(
            tenant_clause(TenantRoleGrant.tenant_id, tenant_id),
            col(TenantRoleGrant.role_id) == role_id,
            *_principal_clause(user_id, group_id),
        )
    ).first()
    if row is None:
        return False
    session.delete(row)
    session.flush()
    invalidate_project_authz()
    return True


def list_tenant_grants(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    user_id: Optional[uuid.UUID] = None,
) -> list[TenantRoleGrant]:
    """Tenant-wide grants, optionally narrowed to one user's direct grants."""
    clauses = [tenant_clause(TenantRoleGrant.tenant_id, tenant_id)]
    if user_id is not None:
        clauses.append(col(TenantRoleGrant.user_id) == user_id)
    stmt = (
        select(TenantRoleGrant)
        .where(*clauses)
        .order_by(col(TenantRoleGrant.created_at), col(TenantRoleGrant.id))
    )
    return list(session.scalars(stmt))


def resolve_tenant_capabilities(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    user_id: Optional[uuid.UUID],
    principal_kind: Literal["user", "service_account"] = "user",
) -> frozenset[str]:
    """The union of capabilities this user holds tenant-wide.

    Returns an empty set for a service account, whose id is not a ``users.id``
    at all.
    """
    capabilities: set[str] = set()
    for role in tenant_roles_for_user(
        session, tenant_id=tenant_id, user_id=user_id, principal_kind=principal_kind
    ):
        capabilities |= resolved_capabilities(role)
    return frozenset(capabilities)


def tenant_roles_for_user(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    user_id: Optional[uuid.UUID],
    principal_kind: Literal["user", "service_account"] = "user",
) -> list[RoleDefinition]:
    """The tenant-wide roles this user holds.

    Direct grants and grants inherited through group membership, in one
    statement. Empty for a service account.

    Every join carries the tenant predicate: the grant row, the role, and the
    group. A read that constrained only the grant row would return another
    tenant's capabilities for a grant whose ``tenant_id`` the ambient stamp had
    rewritten, which is the read/write asymmetry that has bitten this codebase
    before.

    The predicate sits on the *group*, not on the membership row: a
    ``group_members`` row predates tenant stamping in places and can legitimately
    carry a NULL tenant, while the group it belongs to always knows its own.
    """
    if user_id is None or principal_kind != "user":
        return []
    held = tenant_roles_by_user(session, tenant_id=tenant_id, user_ids=[user_id])
    return [role for role, _via_group in held.get(user_id, [])]


def tenant_roles_by_user(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    user_ids: list[uuid.UUID],
) -> dict[uuid.UUID, list[tuple[RoleDefinition, bool]]]:
    """Each user's tenant-wide roles as ``(role, via_group)``, for a page of users.

    The single implementation of the two joins (see :func:`tenant_roles_for_user`
    for why every join carries the tenant predicate), batched over ``user_ids``
    so a user listing costs one query rather than two per row. A role held
    both directly and through a group is reported once, as direct.
    """
    if not user_ids:
        return {}
    direct: sa.Select[Any] = sa.select(
        col(TenantRoleGrant.user_id).label("user_id"),
        col(TenantRoleGrant.role_id).label("role_id"),
        sa.literal(False).label("via_group"),
    ).where(
        tenant_clause(TenantRoleGrant.tenant_id, tenant_id),
        col(TenantRoleGrant.user_id).in_(user_ids),
    )
    via_group: sa.Select[Any] = (
        sa.select(
            col(GroupMember.user_id).label("user_id"),
            col(TenantRoleGrant.role_id).label("role_id"),
            sa.literal(True).label("via_group"),
        )
        .join(TenantRoleGrant, col(TenantRoleGrant.group_id) == col(GroupMember.group_id))
        .join(Group, col(Group.id) == col(GroupMember.group_id))
        .where(
            tenant_clause(TenantRoleGrant.tenant_id, tenant_id),
            tenant_clause(Group.tenant_id, tenant_id),
            col(GroupMember.user_id).in_(user_ids),
        )
    )
    # Both arms in one statement; direct rows sort first so a role held both ways
    # is reported as direct.
    if tenant_id is not None:
        from backend.models.access.users import member_ids

        direct = direct.where(col(TenantRoleGrant.user_id).in_(member_ids(tenant_id)))
        via_group = via_group.where(col(GroupMember.user_id).in_(member_ids(tenant_id)))
    grants = sa.union_all(direct, via_group).subquery("grants")
    rows = session.execute(
        sa.select(grants.c.user_id, RoleDefinition, grants.c.via_group)
        .join(RoleDefinition, col(RoleDefinition.id) == grants.c.role_id)
        .where(tenant_clause(RoleDefinition.tenant_id, tenant_id))
        .order_by(grants.c.via_group)
    ).all()
    held: dict[uuid.UUID, dict[uuid.UUID, tuple[RoleDefinition, bool]]] = {}
    for user_id, role, via in rows:
        held.setdefault(user_id, {}).setdefault(role.id, (role, bool(via)))
    return {user_id: list(roles.values()) for user_id, roles in held.items()}


__all__ = [
    "sync_tenant_admin_grant",
    "tenant_roles_by_user",
    "TenantRolePrincipalError",
    "grant_tenant_role",
    "list_tenant_grants",
    "resolve_tenant_capabilities",
    "revoke_tenant_role",
    "tenant_roles_for_user",
]


def sync_tenant_admin_grant(session: Session, user: "User") -> bool:
    """Make the user's ``tenant_admin`` grant agree with ``users.is_admin``.

    ``users.is_admin`` and the ``tenant_role_grants`` row are two records of one
    authority, and migration 0446 created the second as a SNAPSHOT of the first.
    A snapshot that nobody maintains diverges, and it diverges in the permissive
    direction: once a route reads the grant, clearing the boolean stops revoking
    anything. So every writer of ``is_admin`` calls this in the same transaction,
    and ``test_is_admin_writers_sync_the_tenant_grant`` ratchets the writer list
    so a new one cannot appear without either calling it or being justified.

    Returns True when a row was added or removed, for callers that log.

    Deliberate boundaries, each mirroring how 0439 and 0446 seeded:

    * A NULL-tenant admin is a system operator. They get no grant, because their
      authority comes from ``is_system_admin_request`` and a grant would be a
      second, revocable source of truth for something that is not tenant-scoped.
    * A deactivated user's grant is removed. ``is_active`` is checked by the
      login path, but leaving the row would make a reactivated account silently
      an admin again.
    * The role row is looked up per tenant, because ``role_definitions`` is
      tenant-scoped. A tenant with no seeded row (created after 0446 by a path
      that forgot to seed) yields no grant rather than raising -- the caller is
      usually mid-provisioning and a hard failure there would break onboarding
      for an authorization record that the next sync repairs.
    """
    from backend.core.authz.builtin_roles import BUILTIN_TENANT_ROLE_KEY

    tenant_id = getattr(user, "tenant_id", None)

    # Revoke any tenant_admin grant this user holds in a tenant that is no longer
    # theirs, BEFORE reconciling the current one. `admin_users/update.py` can
    # rewrite `users.tenant_id`, and reconciling only the new tenant left a live
    # grant in the old one -- so moving a tenant-A admin to tenant B made them an
    # admin of both, and demoting them afterwards revoked only B.
    # `resolve_tenant_capabilities` matches on (grant.tenant_id, user_id) and never
    # re-checks that the user still belongs to that tenant, so the stale row is a
    # real authorization record for a tenant the principal has left.
    stale = session.scalars(
        select(TenantRoleGrant)
        .join(RoleDefinition, col(RoleDefinition.id) == col(TenantRoleGrant.role_id))
        .where(
            col(RoleDefinition.builtin) == True,  # noqa: E712
            col(RoleDefinition.scope) == "tenant",
            col(RoleDefinition.key) == BUILTIN_TENANT_ROLE_KEY,
            col(TenantRoleGrant.user_id) == user.id,
        )
    ).all()
    for grant in stale:
        if grant.tenant_id != tenant_id:
            session.delete(grant)
    should_hold = bool(user.is_admin) and bool(getattr(user, "is_active", True))
    if tenant_id is None:
        should_hold = False

    role = session.scalars(
        select(RoleDefinition).where(
            col(RoleDefinition.builtin) == True,  # noqa: E712
            col(RoleDefinition.scope) == "tenant",
            col(RoleDefinition.key) == BUILTIN_TENANT_ROLE_KEY,
            tenant_clause(RoleDefinition.tenant_id, tenant_id),
        )
    ).first()
    if role is None:
        return False

    existing = session.scalars(
        select(TenantRoleGrant).where(
            col(TenantRoleGrant.role_id) == role.id,
            col(TenantRoleGrant.user_id) == user.id,
            tenant_clause(TenantRoleGrant.tenant_id, tenant_id),
        )
    ).first()

    if should_hold and existing is None:
        session.add(
            TenantRoleGrant(
                tenant_id=tenant_id,
                user_id=user.id,
                group_id=None,
                role_id=role.id,
            )
        )
        return True
    if not should_hold and existing is not None:
        session.delete(existing)
        return True
    return False
