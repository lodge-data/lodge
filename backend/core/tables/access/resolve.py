"""Resolve the ambient reader into a :class:`TableAccessScope`.

The scope follows the same ambient state row-level security reads: reviewed
system worker jobs read everything; a request or principal job reads what that
principal's visible tuples and clearances allow. Reads without a principal or
an explicit reviewed system scope are refused.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import (
    get_access_principal,
    worker_system_access_active,
)
from backend.core.tables.access.scope import TableAccessScope

_SYSTEM = TableAccessScope("system")
_VIEWER_SQL = text(
    "SELECT 'tuple' AS kind, visible.tuple_id::text AS value "
    "FROM principal_visible_tuples visible "
    "WHERE visible.principal_kind = :kind AND visible.principal_id = :principal "
    "AND (CAST(:project AS uuid) IS NULL OR visible.project_id = :project) "
    "UNION ALL SELECT 'marking', marking::text "
    "FROM lodge_principal_cleared_markings(CAST(:project AS uuid)) marking"
)


def system_scope() -> TableAccessScope:
    """The scope of a reviewed system worker job; refused anywhere else."""
    from backend.workers.access_context import require_system_access

    require_system_access()
    return _SYSTEM


def current_scope(session: Session, project_id: uuid.UUID | None = None) -> TableAccessScope:
    if worker_system_access_active():
        return _SYSTEM
    principal = get_access_principal()
    if principal is None:
        raise PermissionError("table reads require an authenticated principal or system scope")
    rows = session.execute(
        _VIEWER_SQL,
        {"kind": principal.kind, "principal": principal.principal_id, "project": project_id},
    ).all()
    return TableAccessScope.viewer(
        (value for kind, value in rows if kind == "tuple"),
        (value for kind, value in rows if kind == "marking"),
    )
