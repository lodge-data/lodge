"""Batched admission of known record identifiers for one operation.

Governed reads already exclude invisible rows through row-level security. Code
that holds identifiers from another source (a projection, a cache, a lineage
edge, a notification payload) asks this module which of them the current
principal may not use. One statement checks visibility for a whole batch, and
one more checks the operation's own requirements.

A read served to the public through a published app or an embed also requires
the ``embed`` operation, so every helper here adds it inside
:func:`~backend.modules.permissions.disclosure.public_disclosure`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.relationship_access_sql import network_relationship_access_sql
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.disclosure import is_public_disclosure

#: Identifiers sent per statement. A very long array is a planner problem only.
_CHUNK = 5_000

_RECORD_TABLES: dict[AssetKind, str] = {
    AssetKind.ENTITY: "entities",
    AssetKind.RELATIONSHIP: "entity_relationships",
}


def required_operations(operation: AccessOperation) -> tuple[AccessOperation, ...]:
    """The non-read operations a disclosure for ``operation`` must also satisfy."""
    required: list[AccessOperation] = [] if operation == "read" else [operation]
    if is_public_disclosure() and operation != "embed":
        required.append("embed")
    return tuple(required)


def _table(kind: AssetKind) -> str:
    """The policed table of ``kind``; it must be project-scoped."""
    table = _RECORD_TABLES.get(kind)
    if table is not None:
        return table
    from backend.modules.assets import model_for

    model = model_for(kind)
    if "project_id" not in getattr(model, "__table__").c:
        raise ValueError(f"{kind.value} has no project column; admission cannot be scoped")
    return str(model.__tablename__)


def _chunks(ids: Sequence[uuid.UUID]) -> Iterable[list[uuid.UUID]]:
    for start in range(0, len(ids), _CHUNK):
        yield list(ids[start : start + _CHUNK])


class UngovernedSession(RuntimeError):
    """Admission was asked on a connection row-level security does not police."""


# One statement answers both preconditions: a principal is stamped, and the
# current role is subject to the record policies (not superuser, BYPASSRLS, or
# a member of the table owner, which Postgres exempts).
_GOVERNED_SQL = text(
    "SELECT NULLIF(btrim(current_setting('lodge.principal_kind', true)), '') IS NOT NULL "
    "AND NULLIF(btrim(current_setting('lodge.principal_id', true)), '') IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles r "
    "JOIN pg_catalog.pg_class c ON c.oid = 'public.entities'::regclass "
    "WHERE r.rolname = current_user AND (r.rolsuper OR r.rolbypassrls "
    "OR pg_catalog.pg_has_role(r.oid, c.relowner, 'USAGE')))"
)


def assert_governed(session: Session) -> None:
    """Refuse to decide visibility where every row would look visible.

    The probe never flushes: checking a connection must not write the caller's
    pending ORM changes into the transaction a later read decides from.
    """
    with session.no_autoflush:
        governed = session.execute(_GOVERNED_SQL).scalar_one()
    if not governed:
        raise UngovernedSession(
            "record admission requires a governed connection stamped with a principal"
        )


def visible_ids(
    session: Session, project_id: uuid.UUID, kind: AssetKind, ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The subset of ``ids`` in ``project_id`` the transaction's principal can read.

    Row-level security decides, so the session must be a governed connection
    stamped with the caller. A system connection would see every row and is
    refused with :class:`UngovernedSession`.
    """
    unique = list(dict.fromkeys(ids))
    if not unique:
        return set()
    assert_governed(session)
    relationship = kind == AssetKind.RELATIONSHIP
    statement = text(
        "SELECT id FROM (" + network_relationship_access_sql() + ") admitted"
        if relationship
        else f"SELECT id FROM {_table(kind)} "
        "WHERE id = ANY(CAST(:ids AS uuid[])) AND project_id = :project"
    )
    found: set[uuid.UUID] = set()
    for chunk in _chunks(unique):
        params = (
            {
                "relationship_ids": chunk,
                "project_id": project_id,
                "tenant_id": get_tenant_id(),
                "current_project_branch_id": current_project_branch_id(),
            }
            if relationship
            else {"ids": chunk, "project": project_id}
        )
        found.update(session.execute(statement, params).scalars())
    return found


def operation_denials(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Iterable[uuid.UUID],
    operation: AccessOperation,
) -> dict[uuid.UUID, frozenset[str]]:
    """Targets or fields refused for ``operation`` (plus ``embed`` when public).

    The empty field name means the whole target. Read requirements are not
    reported here: they are enforced by the governed reader.
    """
    unique = list(dict.fromkeys(ids))
    merged: dict[uuid.UUID, set[str]] = {}
    for required in required_operations(operation):
        for chunk in _chunks(unique):
            for target, names in denied_operations(
                session, project_id, kind, chunk, required
            ).items():
                merged.setdefault(target, set()).update(names)
    return {target: frozenset(names) for target, names in merged.items()}


def hidden_ids(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Iterable[uuid.UUID],
    operation: AccessOperation = "read",
) -> set[uuid.UUID]:
    """The subset of ``ids`` that must not be disclosed for ``operation``.

    Invisible records and records whose whole-target requirement for the
    operation is unmet are both hidden. Field-level refusals are reported by
    :func:`operation_denials` and leave the record itself disclosable.
    """
    unique = list(dict.fromkeys(ids))
    if not unique:
        return set()
    readable = visible_ids(session, project_id, kind, unique)
    hidden = set(unique) - readable
    if required_operations(operation):
        denials = operation_denials(session, project_id, kind, readable, operation)
        hidden.update(target for target, names in denials.items() if "" in names)
    return hidden


def withheld_fields(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    ids: Iterable[uuid.UUID],
    operation: AccessOperation,
) -> dict[uuid.UUID, frozenset[str]]:
    """Field names whose values ``operation`` may not disclose, per record."""
    if not required_operations(operation):
        return {}
    return {
        target: frozenset(name for name in names if name)
        for target, names in operation_denials(session, project_id, kind, ids, operation).items()
        if any(names)
    }


__all__ = [
    "UngovernedSession",
    "assert_governed",
    "hidden_ids",
    "operation_denials",
    "required_operations",
    "visible_ids",
    "withheld_fields",
]
