"""Shared bounded entity-window filters for materialization state."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator
from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, select
from sqlmodel import Session, col

from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunEntity,
)

EntityScope = Literal["all", "projection_refresh", "indexable"]


def in_memory_entity_id_windows(
    rows: list[dict[str, Any]],
    size: int,
    scope: EntityScope,
    *,
    distinct: bool,
    include_compiled_existing: bool,
) -> Iterable[list[uuid.UUID]]:
    scoped_rows = rows
    if scope == "projection_refresh":
        scoped_rows = [row for row in rows if not row["is_new"] and row["changed"]]
        if not include_compiled_existing:
            scoped_rows = [row for row in scoped_rows if not row.get("compiled_existing", False)]
    elif scope == "indexable":
        scoped_rows = [
            row
            for row in rows
            if row["is_new"] or row["changed"] or row["property_purged"]
        ]
    ids = [row["entity_id"] for row in scoped_rows]
    if distinct:
        ids = list(dict.fromkeys(ids))
    return (ids[offset : offset + size] for offset in range(0, len(ids), size))


def mark_in_memory_changed_entities(
    rows: list[dict[str, Any]], entity_ids: Iterable[uuid.UUID]
) -> None:
    changed = set(entity_ids)
    if not changed:
        return
    for row in rows:
        if row["entity_id"] in changed:
            row["changed"] = True


def mark_in_memory_property_purged(
    rows: list[dict[str, Any]], entity_ids: Iterable[uuid.UUID]
) -> None:
    marked = set(entity_ids)
    for row in rows:
        if row["entity_id"] in marked:
            row["property_purged"] = True


def durable_entity_scope(
    run_id: uuid.UUID,
    generation: uuid.UUID,
    scope: EntityScope,
    *,
    is_new: bool | None,
    include_compiled_existing: bool,
) -> ColumnElement[bool]:
    entity = TabularMaterializationRunEntity
    clauses: list[ColumnElement[bool]] = [
        col(entity.run_id) == run_id,
        col(entity.generation) == generation,
    ]
    if scope == "projection_refresh":
        clauses.extend(
            [col(entity.is_new).is_(False), col(entity.changed).is_(True)]
        )
        if not include_compiled_existing:
            clauses.append(col(entity.compiled_existing).is_(False))
    elif scope == "indexable":
        clauses.append(
            col(entity.is_new).is_(True)
            | col(entity.changed).is_(True)
            | col(entity.property_purged).is_(True)
        )
    if is_new is not None:
        clauses.append(col(entity.is_new).is_(is_new))
    return and_(*clauses)


def durable_entity_id_windows(
    session: Session,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    size: int,
    scope: EntityScope,
    *,
    is_new: bool | None,
    distinct: bool,
    include_compiled_existing: bool,
) -> Iterator[list[uuid.UUID]]:
    """Yield bounded keyset pages from the durable run ledger."""

    entity = TabularMaterializationRunEntity
    if distinct:
        last_id: uuid.UUID | None = None
        while True:
            stmt = (
                select(col(entity.entity_id))
                .where(
                    durable_entity_scope(
                        run_id,
                        generation,
                        scope,
                        is_new=is_new,
                        include_compiled_existing=include_compiled_existing,
                    )
                )
                .group_by(col(entity.entity_id))
                .order_by(col(entity.entity_id))
                .limit(size)
            )
            if last_id is not None:
                stmt = stmt.where(col(entity.entity_id) > last_id)
            page = list(session.execute(stmt).scalars())
            if not page:
                return
            yield page
            last_id = page[-1]
    last_ordinal = -1
    while True:
        ordered_stmt = (
            select(col(entity.ordinal), col(entity.entity_id))
            .where(
                durable_entity_scope(
                    run_id,
                    generation,
                    scope,
                    is_new=is_new,
                    include_compiled_existing=include_compiled_existing,
                )
            )
            .where(col(entity.ordinal) > last_ordinal)
            .order_by(col(entity.ordinal))
            .limit(size)
        )
        rows = session.execute(ordered_stmt).all()
        if not rows:
            return
        yield [entity_id for _ordinal, entity_id in rows]
        last_ordinal = rows[-1][0]


__all__ = [
    "EntityScope",
    "durable_entity_id_windows",
    "durable_entity_scope",
    "in_memory_entity_id_windows",
    "mark_in_memory_changed_entities",
    "mark_in_memory_property_purged",
]
