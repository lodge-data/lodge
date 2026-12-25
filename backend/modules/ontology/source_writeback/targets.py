"""Where each mapped property's value comes from, so Lodge can write an edit back.

Write-back needs no setup. A property's targets are, in order:

1. The columns the mapping's write-back settings declare, when it declares any.
2. The mapped column itself, when the mapping reads a table synced straight
   from a connector.
3. The synced columns the column's lineage reaches. Every transform stores,
   per output column, the input columns its expression reads
   (``source_columns`` in the snapshot schema). Lodge follows those down to
   synced tables. An empty list means the value is computed (a count, a
   label, a list of tab names), so it has no cell to write.
4. When a snapshot stores no lineage (it predates the tracer), the SQL
   transform that builds the table is traced again from its current query.
5. When neither names the column's inputs, the same-named column of the
   synced tables the table is derived from.

An expression over a computed input (a CASE over a label) is computed too.

Lineage names candidate columns, never a single proven cell. At write time
the record's stored row lineage narrows them to the rows it was built from,
and only a cell that still holds the value Lodge read is written, so a
candidate that does not hold the value is never touched.

A mapping whose table has no synced table upstream (an upload, a table
built in Lodge) is Lodge's own: its values have no source to drift from.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import duckdb
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.transactions import DataTableTransaction
from backend.models.transforms.storage import Transform
from backend.modules.ontology.source_writeback.settings import WritebackSettings

if TYPE_CHECKING:
    from backend.core.transforms.sql.column_sources import Columns

logger = logging.getLogger(__name__)

#: Transform steps followed from a mapping's table; real chains are a handful.
MAX_LINEAGE_HOPS = 8

COMPUTED_REASON = "Lodge computes this from other fields. Edit those fields instead."
UNTRACED_REASON = "Lodge can't tell which source column this comes from."
MISSING_TABLE_REASON = "The table this value is read from is no longer available."


@dataclass(frozen=True)
class Targets:
    """The synced columns one property's value can be written to."""

    #: Synced table -> its candidate columns, in a stable order.
    columns: Mapping[uuid.UUID, tuple[str, ...]] = field(default_factory=dict)
    #: The write-back settings named these columns.
    declared: bool = False
    #: No synced table is upstream: the value is Lodge's own.
    lodge_owned: bool = False
    #: Why nothing can ever be written, when ``columns`` is empty.
    read_only: str | None = None

    @property
    def untraced(self) -> bool:
        return self.read_only == UNTRACED_REASON


class Lineage:
    """Column lineage of one project's tables, each table read once."""

    def __init__(self, session: Session, project_id: uuid.UUID, tenant_id: uuid.UUID | None):
        self.session = session
        self.project_id = project_id
        self.tenant_id = tenant_id
        self._tables: dict[uuid.UUID, DataTable | None] = {}
        self._schemas: dict[uuid.UUID, dict[str, dict[str, Any]]] = {}
        self._upstream: dict[uuid.UUID, set[uuid.UUID]] = {}
        self._traced: dict[tuple[uuid.UUID, str], frozenset[tuple[uuid.UUID, str]] | None] = {}
        self._retraced: dict[uuid.UUID, dict[str, list[dict[str, str]]]] = {}

    def preload(self, ids: set[uuid.UUID]) -> None:
        """Read several tables and their live snapshots' schemas in two queries."""
        from backend.core.ontology.branch_scope import branch_scope_clause

        missing = {table_id for table_id in ids if table_id not in self._tables}
        if not missing:
            return
        found = {
            table.id: table
            for table in self.session.exec(
                select(DataTable).where(
                    col(DataTable.id).in_(missing),
                    DataTable.project_id == self.project_id,
                    branch_scope_clause(DataTable),
                )
            ).all()
        }
        for table_id in missing:
            self._tables[table_id] = found.get(table_id)
        snapshots = {
            table.live_transaction_id: table
            for table in found.values()
            if table.live_transaction_id is not None and table.id not in self._schemas
        }
        if snapshots:
            for snapshot in self.session.exec(
                select(DataTableTransaction).where(col(DataTableTransaction.id).in_(snapshots))
            ).all():
                table = snapshots[snapshot.id]
                if snapshot.datatable_id == table.id:
                    self._schemas[table.id] = {
                        str(c.get("name")): c
                        for c in snapshot.schema_snapshot or []
                        if c.get("name")
                    }

    def table(self, table_id: uuid.UUID) -> DataTable | None:
        if table_id not in self._tables:
            table = visible_scoped_row_or_none(self.session, DataTable, table_id)
            self._tables[table_id] = (
                table if table is not None and table.project_id == self.project_id else None
            )
        return self._tables[table_id]

    def schema(self, table: DataTable) -> dict[str, dict[str, Any]]:
        """The live snapshot's columns, which carry the lineage the transform stored."""
        if table.id not in self._schemas:
            snapshot = (
                self.session.get(DataTableTransaction, table.live_transaction_id)
                if table.live_transaction_id is not None
                else None
            )
            columns = (
                snapshot.schema_snapshot
                if snapshot is not None and snapshot.datatable_id == table.id
                else table.columns
            )
            self._schemas[table.id] = {
                str(column.get("name")): column for column in columns or [] if column.get("name")
            }
        return self._schemas[table.id]

    def retraced(self, table: DataTable) -> dict[str, list[dict[str, str]]]:
        """Column inputs of the SQL transform that builds ``table``, traced from its query now."""
        if table.id not in self._retraced:
            self._retraced[table.id] = self._retrace(table) or {}
        return self._retraced[table.id]

    def _retrace(self, table: DataTable) -> dict[str, list[dict[str, str]]] | None:
        from backend.core.transforms.sql.column_sources import column_dependencies

        producer = str(table.source_filename or "")
        if not producer.startswith("transform:"):
            return None
        try:
            transform_id = uuid.UUID(producer.removeprefix("transform:"))
        except ValueError:
            return None
        transform = visible_scoped_row_or_none(self.session, Transform, transform_id)
        if transform is None or transform.project_id != self.project_id or transform.kind != "sql":
            return None
        inputs: dict[str, Columns] = {}
        for entry in transform.inputs or []:
            name = entry.get("name")
            raw = entry.get("asset_id") or entry.get("id") or entry.get("datatable_id")
            try:
                upstream = self.table(uuid.UUID(str(raw))) if raw else None
            except ValueError:
                upstream = None
            if not isinstance(name, str) or upstream is None:
                continue
            selected = entry.get("columns")
            wanted = {str(c).casefold() for c in selected} if isinstance(selected, list) else None
            inputs[name.lower()] = [
                (column, {(str(upstream.id), column)})
                for column in self.schema(upstream)
                if wanted is None or column.casefold() in wanted
            ]
        outputs = [column for column in self.schema(table) if not is_internal_column(column)]
        try:
            with duckdb.connect() as conn:
                return column_dependencies(conn, transform.source_code, inputs, outputs)
        except duckdb.Error:
            logger.info("Could not re-trace transform %s", transform.id, exc_info=True)
            return None

    def upstream(self, table_id: uuid.UUID) -> set[uuid.UUID]:
        """Every table ``table_id`` is derived from, at any depth (itself excluded)."""
        if table_id not in self._upstream:
            self.load_upstream({table_id})
        return self._upstream[table_id]

    def load_upstream(self, ids: set[uuid.UUID]) -> None:
        """Read the ``derived_from`` lineage of several tables in one query."""
        wanted = {table_id for table_id in ids if table_id not in self._upstream}
        if not wanted:
            return
        rows = self.session.execute(
            text(
                """
                WITH RECURSIVE up(start_id, id, depth) AS (
                    SELECT t, t, 0 FROM unnest(CAST(:ids AS uuid[])) AS t
                    UNION
                    SELECT up.start_id, e.upstream_id, up.depth + 1
                    FROM up JOIN asset_edges e
                      ON e.downstream_kind = 'datatable' AND e.downstream_id = up.id
                     AND e.upstream_kind = 'datatable' AND e.edge_type = 'derived_from'
                     AND e.tenant_id IS NOT DISTINCT FROM CAST(:tenant AS uuid)
                    WHERE up.depth < :hops
                )
                SELECT DISTINCT start_id, id FROM up WHERE id <> start_id
                """
            ),
            {"ids": [str(i) for i in wanted], "tenant": self.tenant_id, "hops": MAX_LINEAGE_HOPS},
        ).all()
        reached: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
        for start, table_id in rows:
            reached[start].add(table_id)
        for table_id in wanted:
            self._upstream[table_id] = reached.get(table_id, set())
        self.preload(wanted | {table_id for ids in reached.values() for table_id in ids})

    def synced_upstream(self, table_id: uuid.UUID) -> list[DataTable]:
        found = [self.table(i) for i in sorted(self.upstream(table_id), key=str)]
        return [t for t in found if t is not None and t.connector_config_id is not None]

    def _by_name(self, table_id: uuid.UUID, column: str) -> frozenset[tuple[uuid.UUID, str]] | None:
        found = frozenset(
            (synced.id, column)
            for synced in self.synced_upstream(table_id)
            if column in self.schema(synced)
        )
        return found or None

    def trace(
        self, table_id: uuid.UUID, column: str, depth: int = 0
    ) -> frozenset[tuple[uuid.UUID, str]] | None:
        """The synced columns ``column`` reads; empty when computed, ``None`` when unknown."""
        key = (table_id, column)
        if key in self._traced:
            return self._traced[key]
        self._traced[key] = None  # a cycle resolves to unknown
        result = self._trace(table_id, column, depth)
        self._traced[key] = result
        return result

    def _trace(
        self, table_id: uuid.UUID, column: str, depth: int
    ) -> frozenset[tuple[uuid.UUID, str]] | None:
        table = self.table(table_id)
        if table is None:
            return None
        if table.connector_config_id is not None:
            return frozenset({(table.id, column)}) if column in self.schema(table) else None
        if depth >= MAX_LINEAGE_HOPS:
            return None
        entry = self.schema(table).get(column)
        refs = entry.get("source_columns") if entry is not None else None
        if not isinstance(refs, list) and entry is not None:
            refs = self.retraced(table).get(column)
        if not isinstance(refs, list):
            return self._by_name(table.id, column)
        inputs = [
            (ref["table_id"], ref["column"])
            for ref in refs
            if isinstance(ref, dict)
            and isinstance(ref.get("column"), str)
            and not is_internal_column(ref["column"])
        ]
        if not inputs:
            return frozenset()
        found: set[tuple[uuid.UUID, str]] = set()
        known = False
        for raw_table, name in inputs:
            try:
                upstream = uuid.UUID(str(raw_table))
            except ValueError:
                continue
            reached = self.trace(upstream, name, depth + 1)
            if reached is not None and not reached:
                # An expression over a computed input (a CASE over a label) is computed too.
                return frozenset()
            if reached is not None:
                known = True
                found |= reached
        return frozenset(found) if known else None


def _narrow(
    reached: frozenset[tuple[uuid.UUID, str]], names: set[str]
) -> dict[uuid.UUID, tuple[str, ...]]:
    """Per table, the candidate columns; a column named like the field wins outright."""
    by_table: dict[uuid.UUID, set[str]] = defaultdict(set)
    for table_id, column in reached:
        by_table[table_id].add(column)
    narrowed: dict[uuid.UUID, tuple[str, ...]] = {}
    for table_id in sorted(by_table, key=str):
        columns = by_table[table_id]
        same = columns & names
        narrowed[table_id] = tuple(sorted(same if len(same) == 1 else columns))
    return narrowed


def property_targets(
    lineage: Lineage,
    mapping: TabularOntologyMapping,
    property_name: str,
    column: str,
    settings: WritebackSettings,
) -> Targets:
    """Where an edit of ``property_name`` (read from ``column``) is written."""
    declared = settings.for_property(property_name).sources
    if declared:
        return Targets(columns={s.datatable_id: (s.column,) for s in declared}, declared=True)
    own = lineage.table(mapping.datatable_id)
    if own is None:
        return Targets(read_only=MISSING_TABLE_REASON)
    if own.connector_config_id is not None:
        return Targets(columns={own.id: (column,)})
    if not lineage.synced_upstream(own.id):
        return Targets(lodge_owned=True)
    reached = lineage.trace(own.id, column)
    if reached is None:
        return Targets(read_only=UNTRACED_REASON)
    if not reached:
        return Targets(read_only=COMPUTED_REASON)
    return Targets(columns=_narrow(reached, {column, property_name}))


__all__ = [
    "COMPUTED_REASON",
    "MAX_LINEAGE_HOPS",
    "MISSING_TABLE_REASON",
    "UNTRACED_REASON",
    "Lineage",
    "Targets",
    "property_targets",
]
