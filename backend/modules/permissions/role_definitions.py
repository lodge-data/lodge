"""Role-definition CRUD and capability resolution.

This is the only module that writes ``role_definitions``. Everything else asks
it what a role means, which is what keeps "what capabilities does this grant
carry" answerable in one place.

Two rules worth stating because they are easy to get wrong:

Built-in roles resolve their capabilities from code
(:mod:`backend.core.authz.builtin_roles`), never from the row. The row stores
``[]`` and a CHECK enforces it. That is what lets a new capability reach every
tenant's ``editor`` without a data migration, while never widening a role a
customer authored by hand.

An engagement role (``project_id`` set) is assignable only inside that project.
:func:`assignable_roles` and :func:`require_assignable_role` enforce it, so a
role written for one customer engagement cannot leak into another project even
if a caller passes its id directly.
"""

from __future__ import annotations

import uuid
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import (
    BUILTIN_ROLE_KEYS,
    BUILTIN_ROLE_LABELS,
    BUILTIN_TENANT_ROLE_KEY,
    capabilities_for,
    grants_project_read_for,
    public_label_for,
)
from backend.core.authz.capabilities import (
    RESERVED_CAPABILITIES,
    TENANT_CAPABILITIES,
    UnknownCapabilityError,
    validate_capability_list,
)
from backend.core.authz.memo import invalidate_project_authz
from backend.models.access.role_definitions import ROLE_SCOPES, RoleDefinition, RoleDefinitionRead
from backend.modules.permissions.tenant_clause import tenant_clause


class RoleInUseError(RuntimeError):
    """Raised when deleting a role that grants still point at.

    The FK is ``ON DELETE RESTRICT``, so the database would refuse anyway. This
    turns that into an error the API can render with a count instead of an
    IntegrityError.
    """

    def __init__(self, role_id: uuid.UUID, grant_count: int) -> None:
        super().__init__(
            f"Role {role_id} still has {grant_count} grant(s); reassign them before deleting it."
        )
        self.role_id = role_id
        self.grant_count = grant_count


class RoleCeilingError(PermissionError):
    """Raised when an author tries to put a capability in a role they do not hold.

    Without this, defining a role is a privilege-escalation primitive: author a
    role holding every governing capability, grant it to yourself, done. The
    ceiling lives here rather than in a router because this module declares
    itself the only writer of the table.
    """

    def __init__(self, exceeded: frozenset[str]) -> None:
        super().__init__(
            "A role cannot grant capabilities its author does not hold: "
            + ", ".join(sorted(exceeded))
        )
        self.exceeded = exceeded


def _require_within_ceiling(resolved: frozenset[str], actor_capabilities: frozenset[str]) -> None:
    exceeded = resolved - actor_capabilities
    if exceeded:
        raise RoleCeilingError(frozenset(exceeded))


class RoleNotAssignableError(ValueError):
    """Raised when a role cannot be granted in the requested scope."""


def stamp_derived_columns(role: RoleDefinition, capabilities: frozenset[str]) -> None:
    """Recompute the two derived columns from a capability set.

    Every write path goes through here. They are stored rather than computed on
    read so project listing stays one query, which means they can drift, which is
    why there is exactly one writer and a contract that pins it.
    """
    role.public_label = public_label_for(capabilities)
    role.grants_project_read = grants_project_read_for(capabilities)


def resolved_capabilities(role: RoleDefinition) -> frozenset[str]:
    """The capability set this role actually carries."""
    return capabilities_for(builtin=role.builtin, key=role.key, stored=role.capabilities)


def to_read_model(role: RoleDefinition) -> RoleDefinitionRead:
    """Serialize a role with its resolved capability set.

    Callers never need to know whether a role is built-in to understand what it
    permits, which is the point of resolving here rather than in the router.
    """
    return RoleDefinitionRead(
        id=role.id,
        project_id=role.project_id,
        scope=role.scope,
        key=role.key,
        name=role.name,
        description=role.description,
        capabilities=sorted(resolved_capabilities(role)),
        builtin=role.builtin,
        public_label=role.public_label,
        grants_project_read=role.grants_project_read,
    )


def seed_builtin_roles(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
) -> list[RoleDefinition]:
    """Ensure ``viewer``/``editor``/``admin`` and ``tenant_admin`` exist for a tenant.

    ``tenant_admin`` is the tenant-scope built-in: the role
    ``sync_tenant_admin_grant`` grants to every ``users.is_admin`` account, and
    the one an operator inspects to see what administering the tenant covers.
    Migration 0446 seeded it only for the tenants that existed then; a tenant
    provisioned without it has admins who hold no grant and a Roles list that
    omits the role entirely.

    Called from tenant provisioning. Idempotent, because a tenant that already
    has its built-ins must not acquire a second set: role resolution would then
    depend on which row a join happened to pick.

    Concurrency-safe by savepoint-and-reread rather than by read-then-insert:
    two provisions racing here would otherwise both see nothing and one would
    lose to the unique constraint. Same shape as ``seed_identity_namespaces``.
    """
    existing = {
        role.key: role
        for role in session.scalars(
            select(RoleDefinition).where(
                tenant_clause(RoleDefinition.tenant_id, tenant_id),
                col(RoleDefinition.project_id).is_(None),
                col(RoleDefinition.builtin).is_(True),
            )
        )
    }
    seeded: list[RoleDefinition] = []
    for key in (*BUILTIN_ROLE_KEYS, BUILTIN_TENANT_ROLE_KEY):
        if key in existing:
            seeded.append(existing[key])
            continue
        name, description = BUILTIN_ROLE_LABELS[key]
        capabilities = capabilities_for(builtin=True, key=key, stored=None)
        row = RoleDefinition(
            tenant_id=tenant_id,
            project_id=None,
            scope="tenant" if key == BUILTIN_TENANT_ROLE_KEY else "project",
            key=key,
            name=name,
            description=description,
            capabilities=[],
            builtin=True,
        )
        stamp_derived_columns(row, capabilities)
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
        except IntegrityError:
            # Another provision seeded this key first. Its row is the winner;
            # re-read rather than failing the whole provisioning transaction.
            existing_row = get_builtin_role(session, key, tenant_id=tenant_id)
            if existing_row is None:
                raise
            seeded.append(existing_row)
            continue
        seeded.append(row)
    return seeded


def get_role(
    session: Session,
    role_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID],
) -> Optional[RoleDefinition]:
    """Fetch one role, scoped to the caller's tenant."""
    return session.scalars(
        select(RoleDefinition).where(
            col(RoleDefinition.id) == role_id,
            tenant_clause(RoleDefinition.tenant_id, tenant_id),
        )
    ).first()


def get_builtin_role(
    session: Session,
    key: str,
    *,
    tenant_id: Optional[uuid.UUID],
) -> Optional[RoleDefinition]:
    """Fetch a tenant's built-in role by key."""
    return session.scalars(
        select(RoleDefinition).where(
            tenant_clause(RoleDefinition.tenant_id, tenant_id),
            col(RoleDefinition.project_id).is_(None),
            col(RoleDefinition.builtin).is_(True),
            col(RoleDefinition.key) == key,
        )
    ).first()


def assignable_roles(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID] = None,
    scope: str = "project",
) -> list[RoleDefinition]:
    """Roles that may be granted in this project: tenant-wide plus this project's own.

    Ordered built-ins first, then by name, so an operator picking from a
    dropdown sees the familiar three before any engagement-specific role.
    """
    clauses = [
        tenant_clause(RoleDefinition.tenant_id, tenant_id),
        col(RoleDefinition.scope) == scope,
    ]
    if project_id is None:
        clauses.append(col(RoleDefinition.project_id).is_(None))
    else:
        clauses.append(
            sa.or_(
                col(RoleDefinition.project_id).is_(None),
                col(RoleDefinition.project_id) == project_id,
            )
        )
    stmt = (
        select(RoleDefinition)
        .where(*clauses)
        .order_by(col(RoleDefinition.builtin).desc(), col(RoleDefinition.name))
    )
    return list(session.scalars(stmt))


def require_assignable_role(
    session: Session,
    role_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID] = None,
    scope: Optional[str] = None,
) -> RoleDefinition:
    """Resolve a role for a grant in this project, or raise.

    Grant helpers call this rather than trusting a caller-supplied id, so an
    engagement role cannot be granted outside the engagement it was written for.
    """
    role = get_role(session, role_id, tenant_id=tenant_id)
    if role is None:
        raise RoleNotAssignableError(f"Role {role_id} does not exist in this tenant.")
    if scope is not None and role.scope != scope:
        raise RoleNotAssignableError(
            f"Role {role_id} has scope {role.scope!r} and cannot be granted as {scope!r}."
        )
    if role.project_id is not None and role.project_id != project_id:
        raise RoleNotAssignableError(
            f"Role {role_id} belongs to project {role.project_id} and cannot be "
            f"granted in project {project_id}."
        )
    return role


def _require_no_reserved_capabilities(capabilities: frozenset[str]) -> None:
    """A custom role may not hold a reserved capability.

    Reserved capabilities (``tenant.administer``) are the acts that make their
    holder an administrator. They reach a principal only through
    ``users.is_admin`` or the built-in tenant_admin role, so a narrower role an
    operator composes can never quietly become one. Shared by ``create_role``
    and ``update_role`` for the same reason as the scope check.
    """
    reserved = sorted(capabilities & RESERVED_CAPABILITIES)
    if reserved:
        raise RoleNotAssignableError(
            f"A custom role cannot hold reserved capabilities: {reserved}. "
            "Grant the built-in tenant admin role instead."
        )


def _require_capabilities_match_scope(capabilities: frozenset[str], scope: str) -> None:
    """A PROJECT-scoped role may not hold tenant capabilities.

    One direction only. A grant on ONE project must not confer authority over the
    whole tenant, so tenant names are refused on a project role. The reverse is
    deliberately allowed: a tenant-scoped role holding project capabilities is the
    intended way to grant someone editor across every project in a tenant, and
    five existing tests in ``test_role_definitions_service`` encode that intent.

    ``resolve_project_authz`` and ``visible_project_ids`` both fold tenant grants,
    so a tenant-scoped role carrying project capabilities grants the same authority
    by direct URL and in project listings.

    Shared by ``create_role`` and ``update_role``. It was on create only, which
    left the whole check bypassable in two calls: create a clean project role,
    then update it with a tenant capability.
    """
    if scope not in ROLE_SCOPES:
        raise RoleNotAssignableError(
            f"Unknown role scope {scope!r}. Valid scopes: {sorted(ROLE_SCOPES)}"
        )
    if scope != "project":
        return
    misscoped = sorted(capabilities & TENANT_CAPABILITIES)
    if misscoped:
        raise RoleNotAssignableError(
            f"A project-scoped role cannot hold tenant capabilities: {misscoped}. "
            "A grant on one project would otherwise confer authority over the "
            "whole tenant."
        )


def _require_scope_location(scope: str, project_id: Optional[uuid.UUID]) -> None:
    if scope == "tenant" and project_id is not None:
        raise RoleNotAssignableError(
            "A tenant-scoped role cannot belong to one project. Use project scope "
            "for an engagement role."
        )


def create_role(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    key: str,
    name: str,
    capabilities: Iterable[str],
    actor_capabilities: frozenset[str],
    description: Optional[str] = None,
    project_id: Optional[uuid.UUID] = None,
    scope: str = "project",
    created_by: Optional[uuid.UUID] = None,
    identifier: Optional[uuid.UUID] = None,
) -> RoleDefinition:
    """Define a custom role.

    ``capabilities`` is validated strictly: an unknown name is a mistake in a
    role definition and must surface when it is authored, not silently at read
    time. Both derived columns are computed here, never supplied by the caller.

    Capabilities must match the scope; see
    :func:`_require_capabilities_match_scope` for why the rule runs in one
    direction and why the reverse is deliberately permitted.

    For built-in roles that separation is structural, since their sets are
    computed from the catalog's own ``scope`` field. A custom role's list is
    caller-supplied, so nothing but that check stands between an operator and a
    ``scope="project"`` role holding ``tenant.user.manage``.

    The admin role API calls this service directly; the ceiling and scope checks
    stay here so every future caller inherits the same non-escalation boundary.
    """
    resolved = frozenset(validate_capability_list(capabilities))
    _require_within_ceiling(resolved, actor_capabilities)
    _require_no_reserved_capabilities(resolved)
    _require_capabilities_match_scope(resolved, scope)
    _require_scope_location(scope, project_id)
    normalized_key = key.strip().lower()
    if normalized_key in BUILTIN_ROLE_KEYS:
        raise RoleNotAssignableError(
            f"{normalized_key!r} is a built-in role key and cannot be reused: it would "
            "shadow the built-in role in every picker that keys on the name."
        )
    row = RoleDefinition(
        id=identifier or uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        scope=scope,
        key=normalized_key,
        name=name.strip(),
        description=description,
        capabilities=sorted(resolved),
        builtin=False,
        created_by=created_by,
    )
    stamp_derived_columns(row, resolved)
    session.add(row)
    session.flush()
    invalidate_project_authz()
    return row


def update_role(
    session: Session,
    role_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID],
    actor_capabilities: frozenset[str],
    name: Optional[str] = None,
    description: Optional[str] = None,
    capabilities: Optional[Iterable[str]] = None,
) -> Optional[RoleDefinition]:
    """Change a custom role. Built-ins are immutable.

    Returns ``None`` when the role does not exist in this tenant. Recomputes the
    derived columns whenever the capability set changes, which is the invariant
    the derived-column drift contract pins.
    """
    role = get_role(session, role_id, tenant_id=tenant_id)
    if role is None:
        return None
    if role.builtin:
        raise RoleNotAssignableError(
            f"Role {role.key!r} is built in; its capabilities are defined in code."
        )
    if name is not None:
        role.name = name.strip()
    if description is not None:
        role.description = description
    if capabilities is not None:
        resolved = frozenset(validate_capability_list(capabilities))
        _require_within_ceiling(resolved, actor_capabilities)
        _require_no_reserved_capabilities(resolved)
        _require_capabilities_match_scope(resolved, role.scope)
        role.capabilities = sorted(resolved)
        stamp_derived_columns(role, resolved)
    session.add(role)
    session.flush()
    invalidate_project_authz()
    return role


__all__ = [
    "RoleCeilingError",
    "RoleInUseError",
    "RoleNotAssignableError",
    "UnknownCapabilityError",
    "assignable_roles",
    "create_role",
    "get_builtin_role",
    "get_role",
    "require_assignable_role",
    "resolved_capabilities",
    "stamp_derived_columns",
    "seed_builtin_roles",
    "to_read_model",
    "update_role",
]
