"""Every Main-visible reference to an entity or relationship resolves on Main.

After a merge, a Main-visible row that names an entity or relationship id Main
cannot see is a hole in Main's graph: the reader that follows it shows nothing
(a merged member whose canonical is a parked working copy, a bundle whose
target is one, a cache row keyed by a copy). The columns are discovered from
the live database catalog, so a new reference column is covered the day it exists:

- every foreign key to ``entities.id`` or ``entity_relationships.id``;
- every ``uuid`` or ``uuid[]`` column named ``*entity_id``/``*entity_ids``
  (``canonical_entity_id``, ``member_entity_id``, ``target_entity_ids``...) or
  ``*relationship_id``/``*relationship_ids``, constrained or not: caches and
  read models carry plain uuid columns;
- every polymorphic ``<name>_id`` beside a ``<name>_kind`` (lineage edges,
  materializations, provenance, tags), for rows whose kind is ``entity`` or
  ``relationship``.

``EXEMPT`` names the matching columns that do not claim Main can read the id,
with the reason. A row is Main-visible by ``main_owned_sql`` (layered tables
include merged members); a table without ``project_branch_id`` is Main-only,
so every row counts. A relationship id resolves to a physical row or to an
observation in a Main-visible relationship bundle (bundle-derived
relationships have no row).

The sacred suite checks every row (``unresolved_main_references``). The
post-merge verification of a real merge cannot scan every table of a large
project, so ``check_main_references`` also takes ``ids``: only references
naming one of those ids are checked (the merge's working copies and sampled
entities), each statement under ``timeout_ms``; a statement that exceeds it
is reported as skipped, never as clean.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql

ENTITIES = "entities"
RELATIONSHIPS = "entity_relationships"
_NAMED = {
    ENTITIES: re.compile(r"(^|_)entity_ids?$"),
    RELATIONSHIPS: re.compile(r"(^|_)relationship_ids?$"),
}
_KINDS = {ENTITIES: "entity", RELATIONSHIPS: "relationship"}

#: Matching columns that name an id without claiming Main can read it.
EXEMPT: dict[tuple[str, str], str] = {
    ("entity_graph_revision_elections", "survivor_entity_id"): (
        "historical survivor elections follow their revision and can name branch-only or "
        "subsequently deleted entities; effective membership references are checked separately"
    ),
    ("entity_search_terms", "entity_id"): (
        "the shared search index contains working-branch rows; search joins entities "
        "and applies branch visibility before returning results"
    ),
    ("project_branch_changes", "resource_id"): (
        "the branch ledger names the branch's own rows, working copies included; it is "
        "branch history, not Main content"
    ),
    ("project_branch_commit_entries", "resource_id"): (
        "a commit's tree names the branch's own rows as committed; branch history"
    ),
}

_COLUMNS_SQL = """
SELECT c.table_name, c.column_name, c.udt_name
FROM information_schema.columns c
JOIN information_schema.tables t
  ON t.table_schema = c.table_schema AND t.table_name = c.table_name
WHERE c.table_schema = current_schema() AND t.table_type = 'BASE TABLE'
"""
_FOREIGN_KEYS_SQL = """
SELECT source.relname, attribute.attname, target.relname
FROM pg_constraint constraint_row
JOIN pg_class source ON source.oid = constraint_row.conrelid
JOIN pg_class target ON target.oid = constraint_row.confrelid
JOIN pg_attribute attribute
  ON attribute.attrelid = constraint_row.conrelid
 AND attribute.attnum = constraint_row.conkey[1]
WHERE constraint_row.contype = 'f' AND cardinality(constraint_row.conkey) = 1
  AND target.relname IN ('entities', 'entity_relationships')
"""


@dataclass(frozen=True)
class Reference:
    table: str
    column: str
    target: str
    is_array: bool = False
    #: The sibling ``*_kind`` column of a polymorphic reference.
    kind_column: str | None = None
    #: Whether the table has ``project_branch_id`` (else every row is Main's).
    labelled: bool = True


def discover_references(session: Session) -> list[Reference]:
    columns: dict[str, dict[str, str]] = {}
    for table, column, udt in session.execute(text(_COLUMNS_SQL)).all():
        columns.setdefault(table, {})[column] = udt
    found: dict[tuple[str, str, str], Reference] = {}

    def add(table: str, column: str, target: str, **options: Any) -> None:
        if (table, column) in EXEMPT or (table == target and column == "id"):
            return
        labelled = "project_branch_id" in columns[table]
        found.setdefault(
            (table, column, target),
            Reference(table, column, target, labelled=labelled, **options),
        )

    for table, column, target in session.execute(text(_FOREIGN_KEYS_SQL)).all():
        if table in columns:
            add(table, column, target)
    for table, table_columns in columns.items():
        for column, udt in table_columns.items():
            if udt not in {"uuid", "_uuid"}:
                continue
            kind_column = f"{column[:-3]}_kind" if column.endswith("_id") else None
            if kind_column in table_columns:
                for target in _NAMED:
                    add(table, column, target, kind_column=kind_column)
                continue
            for target, pattern in _NAMED.items():
                if pattern.search(column):
                    add(table, column, target, is_array=udt == "_uuid")
    return sorted(found.values(), key=lambda ref: (ref.table, ref.column, ref.target))


def _resolves(target: str) -> str:
    if target == ENTITIES:
        return (
            "EXISTS (SELECT 1 FROM entities target WHERE target.id = ref.value AND "
            f"{main_owned_sql('target', table=ENTITIES)})"
        )
    return (
        "(EXISTS (SELECT 1 FROM entity_relationships target WHERE target.id = ref.value AND "
        f"{main_owned_sql('target', table=RELATIONSHIPS)}) OR EXISTS (SELECT 1 FROM "
        "tabular_relationship_bundles bundle WHERE ref.value = ANY(bundle.relationship_ids) "
        f"AND {main_owned_sql('bundle', table='tabular_relationship_bundles')}))"
    )


@contextmanager
def bounded_statement(session: Session, timeout_ms: int) -> Iterator[None]:
    """Run the enclosed statements in a savepoint under ``timeout_ms``.

    A timeout rolls the savepoint back (and the setting with it); otherwise the
    session's previous timeout is restored, so later statements keep theirs.
    """

    with session.begin_nested():
        previous = session.execute(text("SELECT current_setting('statement_timeout')")).scalar()
        session.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
        yield
        session.execute(
            text("SELECT set_config('statement_timeout', :value, true)"), {"value": previous}
        )


def is_statement_timeout(exc: OperationalError) -> bool:
    return "statement timeout" in str(exc)


@dataclass
class ReferenceCheck:
    #: ``table.column -> target: n ids ...`` for every dangling reference.
    problems: list[str] = field(default_factory=list)
    #: ``table.column -> target`` statements that exceeded ``timeout_ms``.
    skipped: list[str] = field(default_factory=list)
    checked: int = 0


def check_main_references(
    session: Session,
    *,
    ids: Sequence[uuid.UUID] | None = None,
    timeout_ms: int | None = None,
    deadline: float | None = None,
    sample: int = 5,
) -> ReferenceCheck:
    """Dangling Main references, optionally only those naming ``ids``.

    Past ``deadline`` (``time.monotonic()``) the remaining columns are skipped.
    """

    result = ReferenceCheck()
    if ids is not None and not ids:
        return result
    params: dict[str, Any] = {"ids": [str(value) for value in ids]} if ids is not None else {}
    for ref in discover_references(session):
        visible = main_owned_sql("source", table=ref.table) if ref.labelled else "TRUE"
        values = (
            f"unnest(source.{ref.column}) AS ref(value)"
            if ref.is_array
            else f"(SELECT source.{ref.column}) AS ref(value)"
        )
        kind = f"AND source.{ref.kind_column} = '{_KINDS[ref.target]}' " if ref.kind_column else ""
        scoped = ""
        if ids is not None:
            # On the source column itself, so an index on it applies.
            scoped = (
                f"AND source.{ref.column} && CAST(:ids AS uuid[]) "
                f"AND ref.value = ANY(CAST(:ids AS uuid[])) "
                if ref.is_array
                else f"AND source.{ref.column} = ANY(CAST(:ids AS uuid[])) "
            )
        statement = text(
            f"SELECT DISTINCT ref.value FROM {ref.table} source CROSS JOIN LATERAL {values} "
            f"WHERE ref.value IS NOT NULL AND {visible} {kind}{scoped}"
            f"AND NOT {_resolves(ref.target)}"
        )
        label = f"{ref.table}.{ref.column} -> {ref.target}"
        if deadline is not None and time.monotonic() >= deadline:
            result.skipped.append(label)
            continue
        try:
            if timeout_ms is None:
                rows = list(session.execute(statement, params).scalars())
            else:
                with bounded_statement(session, timeout_ms):
                    rows = list(session.execute(statement, params).scalars())
        except OperationalError as exc:
            if timeout_ms is None or not is_statement_timeout(exc):
                raise
            result.skipped.append(label)
            continue
        result.checked += 1
        dangling = sorted(str(value) for value in rows)
        if dangling:
            result.problems.append(
                f"{label}: {len(dangling)} ids Main cannot see, e.g. {dangling[:sample]}"
            )
    return result


def unresolved_main_references(session: Session, *, sample: int = 5) -> list[str]:
    """``table.column -> target: n ids, e.g. [...]`` for every dangling Main reference."""

    return check_main_references(session, sample=sample).problems


__all__ = [
    "EXEMPT",
    "Reference",
    "ReferenceCheck",
    "bounded_statement",
    "check_main_references",
    "is_statement_timeout",
    "discover_references",
    "unresolved_main_references",
]
