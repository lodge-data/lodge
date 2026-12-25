"""A merge or split never loses or moves a fact attached to an entity.

Activation changes which entity answers for which: it writes memberships,
archives or restores entity rows, and folds profile edits. It must never
delete a comment, a contribution, a run, a grant or an event, or move one to
another entity. ``count_entity_facts`` counts, per affected entity, the rows
of every table ``ENTITY_FACT_TABLES`` declares as attached to it, and
``assert_fact_parity`` compares two counts taken around the activation:

- read-through and stays-on-member facts keep exactly their count on every
  entity: nothing is removed and nothing moves;
- fold-at-apply facts never lose a row: the survivor may gain its copy;
- historical logs (events, notifications, branch ledgers) never lose a row:
  the activation itself appends events about the entities it touched.

Identity rows (memberships, decisions) and derived caches change by design
and are not counted. Counting the historical logs costs seconds per
activation on a large project (several have no index on the entity column), so the
runtime gate leaves them out and the tests count them with
``include_history=True``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_fact_registry import (
    ENTITY_FACT_TABLES,
    EntityFact,
    FactBehaviour,
)

_EXACT = frozenset({FactBehaviour.READ_THROUGH, FactBehaviour.STAYS_ON_MEMBER})
_NO_LOSS = frozenset({FactBehaviour.FOLD_AT_APPLY, FactBehaviour.HISTORICAL})
_COUNTED = _EXACT | _NO_LOSS

# One counted fact column on one entity: (table, id column, entity id).
FactKey = tuple[str, str, uuid.UUID]

# The counted ids are staged here rather than bound into the statement: an
# activation can change hundreds of thousands of entities (a branch's first
# revision restates every inherited merge), and binding them into each of the
# counted columns' subqueries built a query Postgres could not allocate
# ("invalid memory alloc request size").
_IDS_TABLE = "tmp_fact_parity_ids"
_STAGE_BATCH = 10_000
# A snapshot keeps its own ids and its counts in Postgres until it is checked:
# holding both counts of a large activation as Python dicts can exhaust a
# small resolution worker. Only keys whose count changed come
# back to Python.
_SNAPSHOT_IDS_TABLE = "tmp_fact_parity_snapshot_ids"
_SNAPSHOT_COUNTS_TABLE = "tmp_fact_parity_snapshot_counts"


class FactParityError(RuntimeError):
    """An activation removed or moved a fact the registry says it must keep.

    Deliberately not an ``IdentityResolutionError``: callers that catch those
    record the refusal and commit, while this one is raised after the rewrite
    and must roll the whole transaction back.
    """


@dataclass(frozen=True)
class _CountedColumn:
    table: str
    id_column: str
    #: The polymorphic kind column paired with ``id_column``, if any.
    kind_column: str | None
    #: ``uuid``, ``text``, ``uuid[]``, ``text[]`` or ``jsonb``.
    data_type: str
    behaviour: FactBehaviour

    def select_sql(self, position: int, ids_table: str) -> str:
        """Rows of this column naming one of the ids staged in ``ids_table``, counted per entity.

        Every identifier here comes from the registry, the schema or this
        module, never from a caller.
        """

        column = f"fact.{self.id_column}"
        id_field = "id" if self.data_type in ("uuid", "uuid[]") else "id_text"
        staged = f"(SELECT {id_field} FROM {ids_table})"
        kind = (
            f" AND fact.{self.kind_column} = '{AssetKind.ENTITY.value}'"
            if self.kind_column is not None
            else ""
        )
        if self.data_type in ("uuid", "text"):
            named, listed, matches = column, "", f"{column} IN {staged}"
        else:
            # A list column: the overlap test finds the rows by index, the
            # element filter keeps only the requested ids before grouping.
            staged_array = f"(SELECT array_agg({id_field}) FROM {ids_table})"
            if self.data_type == "jsonb":
                elements = f"jsonb_array_elements_text({column})"
                overlaps = f"jsonb_typeof({column}) = 'array' AND {column} ?| {staged_array}"
            else:
                elements = f"unnest({column})"
                overlaps = f"{column} && {staged_array}"
            named = "named.entity_id"
            listed = f" CROSS JOIN LATERAL {elements} AS named(entity_id)"
            matches = f"{overlaps} AND named.entity_id IN {staged}"
        return (
            f"SELECT {position} AS counted, {named}::text AS entity_id, count(*) AS n "
            f"FROM {self.table} fact{listed} WHERE {matches}{kind} GROUP BY 2"
        )


_COLUMNS_BY_DATABASE: dict[tuple[str, bool], tuple[_CountedColumn, ...]] = {}


def _id_column(fact: EntityFact) -> tuple[str, str | None]:
    """The column holding the entity id, and its kind column when polymorphic."""

    if fact.column.endswith("_kind"):
        return fact.column.removesuffix("_kind") + "_id", fact.column
    return fact.column, None


# How each counted column is compared, straight from the registry.
_BEHAVIOUR = {
    (fact.table, _id_column(fact)[0]): fact.behaviour
    for fact in ENTITY_FACT_TABLES
    if fact.behaviour in _COUNTED
}


def _counted_columns(session: Session, *, include_history: bool) -> tuple[_CountedColumn, ...]:
    """The registry's counted columns with their schema types, read once per database."""

    # A pinned session binds a connection; its engine names the database.
    key = (str(session.get_bind().engine.url), include_history)
    cached = _COLUMNS_BY_DATABASE.get(key)
    if cached is not None:
        return cached
    rows = session.execute(
        text(
            """
            SELECT table_name, column_name, data_type, udt_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = ANY(:tables)
            """
        ),
        {"tables": sorted({fact.table for fact in ENTITY_FACT_TABLES})},
    ).all()
    types: dict[tuple[str, str], str] = {}
    for table, column, data_type, udt_name in rows:
        if data_type == "ARRAY":
            types[(table, column)] = "uuid[]" if udt_name == "_uuid" else "text[]"
        elif data_type in ("uuid", "jsonb"):
            types[(table, column)] = data_type
        else:
            types[(table, column)] = "text"
    counted: list[_CountedColumn] = []
    for fact in ENTITY_FACT_TABLES:
        if fact.behaviour is FactBehaviour.HISTORICAL and not include_history:
            continue
        if fact.behaviour not in _COUNTED:
            continue
        id_column, kind_column = _id_column(fact)
        data_type = types.get((fact.table, id_column))
        if data_type is None:
            # The contract test fails on a registry entry the schema lacks;
            # here it would only mean nothing is counted, so say so loudly.
            raise FactParityError(
                f"{fact.table}.{id_column} is in ENTITY_FACT_TABLES but not in the schema"
            )
        counted.append(
            _CountedColumn(
                table=fact.table,
                id_column=id_column,
                kind_column=kind_column,
                data_type=data_type,
                behaviour=fact.behaviour,
            )
        )
    columns = tuple(counted)
    _COLUMNS_BY_DATABASE[key] = columns
    return columns


def count_entity_facts(
    session: Session, entity_ids: Iterable[uuid.UUID], *, include_history: bool = False
) -> dict[FactKey, int]:
    """Rows of each counted registry column naming each id, keyed per entity.

    Read in one statement, so both counts around an activation see the same
    snapshot rules. Entities with no rows in a column are absent.
    """

    ids = sorted(set(entity_ids), key=str)
    if not ids:
        return {}
    columns = _counted_columns(session, include_history=include_history)
    _stage_ids(session, ids, table=_IDS_TABLE)
    rows = session.execute(text(_count_statement(columns, ids_table=_IDS_TABLE))).all()
    # On failure the caller's rollback removes the table with the transaction
    # that created it; dropping here would mask the error in an aborted one.
    session.execute(text(f"DROP TABLE {_IDS_TABLE}"))
    return _keyed(columns, ((position, entity, n) for position, entity, n in rows))


@dataclass(frozen=True)
class FactSnapshot:
    """Counts taken before an activation, held in Postgres until checked.

    Valid within the transaction that took it: the caller checks it with
    ``assert_fact_parity_since`` before committing, and a rollback discards it.
    """

    columns: tuple[_CountedColumn, ...]
    has_ids: bool


def snapshot_entity_facts(
    session: Session, entity_ids: Iterable[uuid.UUID], *, include_history: bool = False
) -> FactSnapshot:
    """Count the facts attached to ``entity_ids`` into a temp table."""

    ids = sorted(set(entity_ids), key=str)
    columns = _counted_columns(session, include_history=include_history)
    if not ids:
        return FactSnapshot(columns=columns, has_ids=False)
    _stage_ids(session, ids, table=_SNAPSHOT_IDS_TABLE)
    session.execute(text(f"DROP TABLE IF EXISTS {_SNAPSHOT_COUNTS_TABLE}"))
    session.execute(
        text(
            f"CREATE TEMPORARY TABLE {_SNAPSHOT_COUNTS_TABLE} AS "
            f"{_count_statement(columns, ids_table=_SNAPSHOT_IDS_TABLE)}"
        )
    )
    return FactSnapshot(columns=columns, has_ids=True)


def assert_fact_parity_since(session: Session, snapshot: FactSnapshot) -> None:
    """Recount the snapshot's ids and raise unless every fact it counted is kept.

    The comparison runs in Postgres and returns only the keys whose count
    changed; ``assert_fact_parity`` then applies the per-column rule to them.
    """

    if not snapshot.has_ids:
        return
    rows = session.execute(
        text(
            f"""
            WITH recounted AS (
                {_count_statement(snapshot.columns, ids_table=_SNAPSHOT_IDS_TABLE)}
            )
            SELECT counted, entity_id, coalesce(was.n, 0), coalesce(recounted.n, 0)
            FROM {_SNAPSHOT_COUNTS_TABLE} was
            FULL JOIN recounted USING (counted, entity_id)
            WHERE was.n IS DISTINCT FROM recounted.n
            """
        )
    ).all()
    session.execute(text(f"DROP TABLE {_SNAPSHOT_COUNTS_TABLE}, {_SNAPSHOT_IDS_TABLE}"))
    before = _keyed(snapshot.columns, ((p, e, was) for p, e, was, _ in rows if was))
    after = _keyed(snapshot.columns, ((p, e, now) for p, e, _, now in rows if now))
    assert_fact_parity(before=before, after=after)


def _count_statement(columns: tuple[_CountedColumn, ...], *, ids_table: str) -> str:
    return "\nUNION ALL\n".join(
        column.select_sql(position, ids_table) for position, column in enumerate(columns)
    )


def _keyed(
    columns: tuple[_CountedColumn, ...], rows: Iterable[tuple[int, str, int]]
) -> dict[FactKey, int]:
    counts: dict[FactKey, int] = {}
    for position, entity_text, n in rows:
        column = columns[position]
        counts[(column.table, column.id_column, uuid.UUID(entity_text))] = int(n)
    return counts


def _stage_ids(session: Session, ids: list[uuid.UUID], *, table: str) -> None:
    """Load ``ids`` into a fresh temp table, in bounded batches."""

    session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    session.execute(
        text(f"CREATE TEMPORARY TABLE {table} (id uuid PRIMARY KEY, id_text text NOT NULL)")
    )
    for start in range(0, len(ids), _STAGE_BATCH):
        batch = ids[start : start + _STAGE_BATCH]
        session.execute(
            text(
                f"INSERT INTO {table} (id, id_text) "
                "SELECT staged, staged::text FROM unnest(CAST(:ids AS uuid[])) AS staged"
            ),
            {"ids": batch},
        )
    session.execute(text(f"ANALYZE {table}"))


def assert_fact_parity(
    *,
    before: Mapping[FactKey, int],
    after: Mapping[FactKey, int],
) -> None:
    """Raise unless ``after`` keeps every fact ``before`` counted.

    ``before`` and ``after`` come from ``count_entity_facts`` over the same
    ids. Exact columns must match per entity; fold-at-apply columns may only
    grow.
    """

    problems: list[str] = []
    for key in sorted(set(before) | set(after), key=lambda item: (item[0], item[1], str(item[2]))):
        table, column, entity_id = key
        was, now = before.get(key, 0), after.get(key, 0)
        kept = now >= was if _BEHAVIOUR[(table, column)] in _NO_LOSS else now == was
        if not kept:
            problems.append(f"{table}.{column} on {entity_id}: {was} -> {now}")
    if problems:
        shown = "; ".join(problems[:20])
        more = f" (and {len(problems) - 20} more)" if len(problems) > 20 else ""
        raise FactParityError(
            f"the activation would remove or move {len(problems)} attached facts: {shown}{more}"
        )


__all__ = [
    "FactKey",
    "FactParityError",
    "FactSnapshot",
    "assert_fact_parity",
    "assert_fact_parity_since",
    "count_entity_facts",
    "snapshot_entity_facts",
]
