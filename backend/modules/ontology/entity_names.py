"""Exact-name lookup of active entities, served by ``ix_entities_active_type_normalized_name``.

Row security stops the runtime role from using that index directly, so lookups
take candidate ids from ``lodge_entity_ids_by_name`` (migration 0978) and read
the rows by id under the caller's own policies.

The SQL expression must stay byte-identical to the index expression (migration
0290) or the planner falls back to scanning the type: trim, collapse runs of
whitespace to one space, lowercase.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity


def normalize_entity_name(name: str) -> str:
    """Python mirror of the index expression: trim, collapse whitespace, lowercase."""

    return " ".join(name.split()).lower()


def entity_has_name(
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    names: Iterable[str],
    *,
    entity_type: str | None = None,
) -> ColumnElement[bool]:
    """Condition: an active entity with one of these normalized names.

    ``entity_type`` None covers every type the project defines.
    """

    candidates: Any = text(
        "SELECT lodge_entity_ids_by_name("
        "CAST(:name_project AS uuid), CAST(:name_tenant AS uuid), "
        "CAST(:name_type AS text), CAST(:name_values AS text[]))"
    ).bindparams(
        name_project=project_id,
        name_tenant=tenant_id,
        name_type=entity_type,
        name_values=sorted(names),
    )
    return col(Entity.id).in_(candidates)


def find_active_entity_id_by_name(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    name: str,
) -> uuid.UUID | None:
    """An active entity of ``entity_type`` whose normalized name equals ``name``'s."""

    normalized = normalize_entity_name(name)
    if not normalized:
        return None
    statement = (
        select(Entity.id)
        .where(col(Entity.project_id) == project_id)
        .where(
            col(Entity.tenant_id).is_(None)
            if tenant_id is None
            else col(Entity.tenant_id) == tenant_id
        )
        .where(col(Entity.entity_type) == entity_type)
        .where(entity_has_name(project_id, tenant_id, [normalized], entity_type=entity_type))
        .where(col(Entity.archived_at).is_(None))
        .limit(1)
    )
    return session.scalar(statement)


__all__ = [
    "entity_has_name",
    "find_active_entity_id_by_name",
    "normalize_entity_name",
]
