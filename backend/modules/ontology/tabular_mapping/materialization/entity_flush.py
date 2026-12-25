"""Write a materialization flush's changed entities in chunked statements.

The ORM writes each dirty entity with its own ``UPDATE ... WHERE id = :id``,
so every statement-level trigger on ``entities`` fires once per row, and
nothing between those statements notices a cancelled run.

This listener runs inside the same ``before_flush`` dispatch, after the
branch-scope guard, the branch ledger collection, write authorization, and
the materialization input fence have all seen the dirty rows. It writes the
same columns with the same values the ORM would, grouped by the exact set of
changed columns so column-scoped row triggers fire exactly as before, in
chunks of ``_CHUNK_SIZE`` rows, probing the run before each chunk. The
written attributes are then marked committed, so the ORM flush that follows
emits no UPDATE for them and still completes its post-flush bookkeeping.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, cast

from sqlalchemy import Table, bindparam, inspect, text
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.orm.state import InstanceState
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity

_CHUNK_SIZE = 2000
_PROGRESS_KEY = "tabular_entity_flush_progress"
_COLUMN_TYPES_KEY = "tabular_entity_flush_column_types"
_PROGRESS_STAGE = "persisting_entity_values"

_ENTITY_TABLE = cast(Table, cast(Any, Entity).__table__)

#: Attributes the statement can SET by key: each maps onto one same-named
#: ``entities`` column. Any other change, and ``id`` (the join key), stays on
#: the ORM, which knows its real column.
_DIRECT_COLUMN_KEYS = frozenset(
    attribute.key
    for attribute in inspect(Entity).column_attrs
    if [column.name for column in attribute.columns] == [attribute.key]
    and attribute.columns[0].table is _ENTITY_TABLE
) - {"id"}

_COLUMN_TYPES_SQL = text(
    "SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
    "WHERE a.attrelid = 'public.entities'::regclass AND a.attnum > 0 AND NOT a.attisdropped"
)

ProgressCallback = Callable[[str, int | None, int | None], None]
_Change = tuple[Entity, dict[str, Any]]


@contextmanager
def entity_flush_progress(
    session: Session, progress_callback: ProgressCallback | None
) -> Iterator[None]:
    """Report chunked entity writes as this run's nested entity-save stage."""

    previous = session.info.get(_PROGRESS_KEY)
    session.info[_PROGRESS_KEY] = progress_callback
    try:
        yield
    finally:
        session.info[_PROGRESS_KEY] = previous


def chunked_entity_flush_listener(
    check_run: Callable[[Session], None],
) -> Callable[[Session, Any, Any], None]:
    """``before_flush`` listener; ``check_run`` raises when the run must stop."""

    def write_dirty_entities(session: Session, _context: Any, instances: Any) -> None:
        if instances:
            # A subset flush names its own objects; leave it to the ORM.
            return
        chunks = _changed_entity_chunks(session)
        if not chunks:
            return
        report: ProgressCallback | None = session.info.get(_PROGRESS_KEY)
        total = sum(len(chunk) for chunk in chunks)
        written = 0
        with session.no_autoflush:
            column_types = _deployed_column_types(session)
            for chunk in chunks:
                if report is not None:
                    report(_PROGRESS_STAGE, written, total)
                check_run(session)
                _write_chunk(session, chunk, column_types)
                written += len(chunk)
        if report is not None:
            report(_PROGRESS_STAGE, written, total)

    return write_dirty_entities


def _changed_entity_chunks(session: Session) -> list[Sequence[_Change]]:
    mapper_events = inspect(Entity).dispatch
    if mapper_events.before_update or mapper_events.after_update:
        # Per-row mapper hooks only run on the ORM's own UPDATE.
        return []
    deleted = session.deleted
    rows = [row for row in session.dirty if type(row) is Entity and row not in deleted]
    if len(rows) < 2:
        # One row is one statement either way; keep the ORM's own write.
        return []
    groups: dict[tuple[str, ...], list[_Change]] = {}
    now = utcnow()
    for row in rows:
        state = inspect(row)
        if state is None:
            raise ValueError("Cannot inspect a pending entity update")
        changes = _net_column_changes(state)
        if not changes:
            continue
        # The ORM applies the column's onupdate only when nothing set it.
        changes.setdefault("updated_at", now)
        groups.setdefault(tuple(sorted(changes)), []).append((row, changes))
    if sum(len(group) for group in groups.values()) < 2:
        return []
    return [
        group[start : start + _CHUNK_SIZE]
        for group in groups.values()
        for start in range(0, len(group), _CHUNK_SIZE)
    ]


def _net_column_changes(state: InstanceState[Any]) -> dict[str, Any]:
    """The columns the ORM would SET for this row; empty leaves the row to the ORM."""

    if not state.persistent:
        return {}
    changes: dict[str, Any] = {}
    # ``committed_state`` holds exactly the attributes the ORM's UPDATE reads.
    for key in state.committed_state:
        added = state.attrs[key].history.added
        if not added:
            continue
        if key not in _DIRECT_COLUMN_KEYS or hasattr(added[0], "__clause_element__"):
            return {}
        changes[key] = added[0]
    return changes


def _deployed_column_types(session: Session) -> dict[str, str]:
    """``entities`` column types as deployed (``properties`` may still be json)."""

    connection = session.connection()
    cached = connection.info.get(_COLUMN_TYPES_KEY)
    if cached is None:
        cached = {str(name): str(sql_type) for name, sql_type in session.execute(_COLUMN_TYPES_SQL)}
        connection.info[_COLUMN_TYPES_KEY] = cached
    return cast(dict[str, str], cached)


def _write_chunk(session: Session, chunk: Sequence[_Change], column_types: dict[str, str]) -> None:
    keys = sorted(chunk[0][1])
    columns = ("id", *keys)
    quote = session.get_bind().dialect.identifier_preparer.quote
    params: list[Any] = []
    tuples: list[str] = []
    for index, (row, changes) in enumerate(chunk):
        values = {"id": row.id, **changes}
        cells: list[str] = []
        for position, column in enumerate(columns):
            name = f"v{index}_{position}"
            params.append(bindparam(name, values[column], type_=_ENTITY_TABLE.c[column].type))
            cells.append(f"CAST(:{name} AS {column_types[column]})")
        tuples.append(f"({', '.join(cells)})")
    assignments = ", ".join(f"{quote(key)} = staged.{quote(key)}" for key in keys)
    statement = text(
        f"UPDATE entities AS entity SET {assignments} "
        f"FROM (VALUES {', '.join(tuples)}) "
        f"AS staged({', '.join(quote(column) for column in columns)}) "
        "WHERE entity.id = staged.id"
    ).bindparams(*params)
    updated = cast(CursorResult[Any], session.execute(statement)).rowcount
    if updated != len(chunk):
        raise StaleDataError(
            f"UPDATE statement on table 'entities' expected to update {len(chunk)} row(s); "
            f"{updated} were matched."
        )
    for row, changes in chunk:
        for key, value in changes.items():
            set_committed_value(row, key, value)


__all__ = ["chunked_entity_flush_listener", "entity_flush_progress"]
