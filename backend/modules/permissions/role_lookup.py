"""Resolve a grant's role between its stored row and its name.

The four grant tables reference ``role_definitions`` by id now, but the service
layer above them still speaks role NAMES -- ``add_member(role="editor")``,
``grant_group_role(role="admin")``. That is deliberate and it is what kept the
``role_id`` migration to a dozen files instead of hundreds: the caller's
vocabulary did not have to change for the storage to.

The two directions are not symmetric, and the asymmetry is the point of the whole
change:

* NAME -> ROW is a lookup that can fail, and failing is correct. A name with no
  definition in that tenant is a caller error, not a grant to invent.
* ROW -> CAPABILITIES is the read path, and it must go through the row rather
  than the name. A custom role's capabilities live only in its ``capabilities``
  column; narrowing it to a name first would lose exactly the thing the tenant
  defined it for.

``ROW -> NAME`` also exists, for wire shapes and audit records that have always
carried a role label. It is display, never authorization.
"""

from __future__ import annotations

import uuid
from typing import Iterable, Optional

from sqlmodel import Session, col, select

from backend.models.access.role_definitions import RoleDefinition
from backend.modules.permissions.tenant_clause import tenant_clause


class UnknownRoleError(ValueError):
    """No role definition with that key exists for the tenant."""


def role_row_for_key(
    session: Session,
    *,
    key: str,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID] = None,
) -> RoleDefinition:
    """The role row a grant should point at, or raise.

    A project-scoped custom role (``project_id`` set) shadows the tenant-wide one
    of the same key, which is the per-engagement mechanism: one nullable column,
    no extra table. The tenant-wide row is the fallback.

    Raises rather than returning ``None`` because every caller is about to write a
    grant, and a grant with no role is not a thing the schema can hold.
    """
    stmt = (
        select(RoleDefinition)
        .where(
            col(RoleDefinition.key) == key,
            col(RoleDefinition.scope) == "project",
            tenant_clause(RoleDefinition.tenant_id, tenant_id),
        )
        .order_by(col(RoleDefinition.project_id).is_(None))  # project-specific first
    )
    if project_id is not None:
        rows = [row for row in session.scalars(stmt) if row.project_id in (None, project_id)]
    else:
        rows = [row for row in session.scalars(stmt) if row.project_id is None]
    if not rows:
        raise UnknownRoleError(
            f"No project role {key!r} is defined for this tenant. Built-in roles "
            "are seeded per tenant; a custom role must be created before it can "
            "be granted."
        )
    return rows[0]


def role_id_for_key(
    session: Session,
    *,
    key: str,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID] = None,
) -> uuid.UUID:
    """The id to store on a grant. Raises like :func:`role_row_for_key`."""
    return role_row_for_key(session, key=key, tenant_id=tenant_id, project_id=project_id).id


def key_for_role_id(session: Session, role_id: Optional[uuid.UUID]) -> Optional[str]:
    """The role's name, for a wire field or an audit record. Never a gate."""
    if role_id is None:
        return None
    row = session.get(RoleDefinition, role_id)
    return row.key if row is not None else None


def role_keys_for_ids(
    session: Session, role_ids: "Iterable[Optional[uuid.UUID]]"
) -> "dict[uuid.UUID, str]":
    """Batched ROW -> NAME, for surfaces that render a whole list of grants.

    The access report shows one row per principal per source, so resolving names
    one at a time would be a query per grant. Display only, like its singular
    sibling.
    """
    wanted = {rid for rid in role_ids if rid is not None}
    if not wanted:
        return {}
    rows = session.scalars(select(RoleDefinition).where(col(RoleDefinition.id).in_(wanted))).all()
    return {row.id: row.key for row in rows}


__all__ = [
    "UnknownRoleError",
    "key_for_role_id",
    "role_id_for_key",
    "role_keys_for_ids",
    "role_row_for_key",
]
