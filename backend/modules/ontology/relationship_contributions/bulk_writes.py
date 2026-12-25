"""Set-based writers for relationship contributions.

The ORM bulk helpers (``bulk_save_objects``, ``bulk_update_mappings``) degrade
to one round trip per row on psycopg2: a large batch spends minutes in a
single ``UPDATE ... WHERE id = %s`` executed once per row. These writers move the fan-out into
Postgres: new rows go through COPY, updates go through one ``UPDATE ... FROM (VALUES ...)`` per
chunk.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast

from psycopg2.extras import Json, execute_values
from sqlalchemy import Table, inspect, select
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_values
from backend.models.base import utcnow
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)

_TABLE: Table = cast(Any, OntologyRelationshipContribution).__table__
_UPDATE_CHUNK = 5000


def _row_values(contribution: Any, table: Table) -> dict[str, Any]:
    now = utcnow()
    values: dict[str, Any] = {}
    for column in table.columns:
        values[column.name] = getattr(contribution, column.key, None)
    values["id"] = values.get("id") or uuid.uuid4()
    values["created_at"] = values.get("created_at") or now
    values["updated_at"] = values.get("updated_at") or now
    if values.get("relationship_properties") is None:
        values["relationship_properties"] = {}
    for name, fallback in (
        ("status", "active"),
        ("review_status", "accepted"),
        ("polarity", "asserted"),
    ):
        if values.get(name) is None:
            values[name] = fallback
    return values


def persist_contribution_rows(
    session: Session,
    contributions: Sequence[Any],
) -> int:
    """Write contribution objects: COPY the new ones, set-based UPDATE the rest.

    Works for any single-table contribution model (relationship contributions,
    entity tabular contributions): the table comes from the objects' class.
    """

    if not contributions:
        return 0
    table = cast(Table, type(contributions[0]).__table__)
    inserts: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    for contribution in contributions:
        state = inspect(contribution)
        values = _row_values(contribution, table)
        if state.persistent or state.detached:
            updates.append(values)
        else:
            inserts.append(values)
    if inserts:
        copy_insert_values(session, table=table, values=inserts)
    update_contribution_rows(session, updates, table=table)
    return len(contributions)


def update_contribution_rows(
    session: Session,
    updates: Sequence[Mapping[str, Any]],
    *,
    table: Table = _TABLE,
) -> int:
    """Apply ``{"id": ..., column: value}`` updates with one statement per chunk."""

    if not updates:
        return 0
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        changed = 0
        for row in updates:
            row = dict(row)
            row_id = row.pop("id")
            current = session.execute(select(table).where(table.c.id == row_id)).mappings().first()
            if current is not None and not any(
                current.get(name) != value for name, value in row.items() if name != "updated_at"
            ):
                continue
            session.execute(table.update().where(table.c.id == row_id).values(**row))
            changed += 1
        return changed

    columns = [name for name in updates[0] if name != "id"]
    for row in updates[1:]:
        for name in row:
            if name != "id" and name not in columns:
                columns.append(name)
    quote = bind.dialect.identifier_preparer.quote
    casts = {column.name: column.type.compile(dialect=bind.dialect) for column in table.columns}
    template = "(" + ", ".join(f"%s::{casts[name]}" for name in ("id", *columns)) + ")"
    assignments = ", ".join(f"{quote(name)} = v.{quote(name)}" for name in columns)
    value_columns = ", ".join(quote(name) for name in ("id", *columns))
    comparison_columns = [name for name in columns if name != "updated_at"]
    changed_predicate = " OR ".join(
        f"c.{quote(name)} IS DISTINCT FROM v.{quote(name)}" for name in comparison_columns
    )
    where = f"c.id = v.id AND ({changed_predicate})" if changed_predicate else "c.id = v.id"
    statement = (
        f"UPDATE {quote(table.name)} AS c SET {assignments} "  # noqa: S608 - identifiers are quoted column names
        f"FROM (VALUES %s) AS v ({value_columns}) WHERE {where}"
    )
    cursor = session.connection().connection.cursor()
    changed = 0
    try:
        for start in range(0, len(updates), _UPDATE_CHUNK):
            rows = [
                tuple(_bind_value(row.get(name)) for name in ("id", *columns))
                for row in updates[start : start + _UPDATE_CHUNK]
            ]
            execute_values(
                cursor,
                statement,
                rows,
                template=template,
                page_size=_UPDATE_CHUNK,
            )
            changed += max(cursor.rowcount, 0)
    finally:
        cursor.close()
    # ``execute_values`` leaves rowcount at the number of tuples actually
    # changed. Returning it makes unchanged reruns visible to callers and
    # prevents counting skipped WAL/index work as a write product.
    return changed


def _bind_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return Json(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value
    return value


__all__ = ["persist_contribution_rows", "update_contribution_rows"]
