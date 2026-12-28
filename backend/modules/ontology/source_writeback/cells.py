"""Find the source cells an entity property's value was read from.

A property is source-backed when an active tabular mapping that contributes
to the entity maps it. The mapping's contribution names the mapping-table row
(its identity values, in the snapshot materialization read). From there:

- When the mapping reads a table synced straight from a connector, the cell
  is that row and the property's source column (the mapped column unless the
  write-back settings name another).
- When it reads a derived table, Lodge follows the row lineage every
  transform stores (``__lodge_row_sources``) down through the input
  snapshots to rows of the synced tables the property's targets name
  (``targets.py``: declared settings, else column lineage), and takes the
  target columns. A cell is written only when it holds the value Lodge read
  (or its declared source form). When several target columns of one row
  hold that value, Lodge cannot tell which one the field is and writes none.

Every reason a value has no writable cell is returned as plain words, never
raised, so the caller applies the mapping's "cannot write" policy.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, visible_scoped_row_or_none
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    is_internal_column,
)
from backend.core.tables.storage.tiered_read import open_row_stream
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.source_writeback.row_lineage import (
    MAX_LINEAGE_DEPTH,
    MAX_LINEAGE_ROWS,
    _lineage_untraced,
    _rows_where,
    _Walk,
)
from backend.modules.ontology.source_writeback.settings import (
    PropertyWriteback,
    WritebackSettings,
    parse_settings,
    same_value,
    value_key,
)
from backend.modules.ontology.source_writeback.targets import (
    COMPUTED_REASON,
    UNTRACED_REASON,
    Lineage,
    Targets,
    property_targets,
)

#: Mapping-table rows one identity may name (aggregating mappings fold several).
MAX_MAPPING_ROWS = 50


@dataclass(frozen=True)
class SourceCell:
    """One cell of a connector-synced table that a property's value was read from."""

    table: DataTable
    transaction_id: uuid.UUID | None
    row: Mapping[str, Any]
    column: str
    #: The column names of the snapshot the row was read from, in source order.
    columns: tuple[str, ...]

    @property
    def read_value(self) -> Any:
        return self.row.get(self.column)

    @property
    def row_id(self) -> str:
        return str(self.row.get(INTERNAL_ROW_ID_COLUMN) or "")

    @property
    def key(self) -> tuple[uuid.UUID, str, str]:
        return (self.table.id, self.row_id, self.column)


@dataclass
class PropertySource:
    """Where one property of one entity comes from, and what can be written."""

    mapping: TabularOntologyMapping
    settings: WritebackSettings
    property_name: str
    #: The value the mapping last read for this entity (the mapping-table row's cell).
    read_value: Any
    cells: list[SourceCell] = field(default_factory=list)
    #: Why the value has no writable cell; ``None`` when ``cells`` is the answer.
    unwritable: str | None = None
    #: The source says nothing about this record's value and has no cell for it:
    #: an edit is kept in Lodge until the source gives a value of its own.
    unsourced: bool = False

    @property
    def config(self) -> PropertyWriteback:
        return self.settings.for_property(self.property_name)


def _mapped_column(mapping: TabularOntologyMapping, property_name: str) -> str | None:
    for item in (mapping.mapping_config or {}).get("property_mappings") or []:
        if isinstance(item, dict) and item.get("property") == property_name:
            column = item.get("column")
            return str(column) if column else None
    return None


def _snapshot_columns(
    session: Session, table: DataTable, transaction_id: uuid.UUID | None
) -> tuple[str, ...]:
    snapshot = (
        session.get(DataTableTransaction, transaction_id) if transaction_id is not None else None
    )
    schema = (
        snapshot.schema_snapshot
        if snapshot is not None and snapshot.datatable_id == table.id
        else table.columns
    )
    return tuple(str(column["name"]) for column in schema or [])


def _cells_in_rows(
    session: Session,
    rows: list[tuple[DataTable, uuid.UUID | None, dict[str, Any]]],
    columns_by_table: Mapping[uuid.UUID, tuple[str, ...]],
) -> list[SourceCell]:
    cells: dict[tuple[uuid.UUID, str, str], SourceCell] = {}
    for table, snapshot, row in rows:
        columns = _snapshot_columns(session, table, snapshot)
        for column in columns_by_table[table.id]:
            if column not in columns:
                continue
            cell = SourceCell(table, snapshot, row, column, columns)
            cells.setdefault(cell.key, cell)
    return list(cells.values())


def _ambiguous(cells: list[SourceCell]) -> str | None:
    """Why Lodge cannot tell which of a row's cells is the field, when several hold its value."""
    by_row: dict[tuple[uuid.UUID, str], list[SourceCell]] = {}
    for cell in cells:
        by_row.setdefault((cell.table.id, cell.row_id), []).append(cell)
    for same_row in by_row.values():
        if len(same_row) > 1:
            names = ", ".join(sorted(cell.column for cell in same_row))
            return (
                f"Several columns of {same_row[0].table.display_name!r} hold this value "
                f"({names}), so Lodge can't tell which one this field is. Pick the column "
                "in this mapping's write-back settings."
            )
    return None


def _no_cell(source: PropertySource, reason: str) -> PropertySource:
    """No cell can take the value: Lodge keeps an edit the source has no value to disagree with."""
    if value_key(source.read_value) == "":
        source.unsourced = True
    else:
        source.unwritable = reason
    return source


def _matching(source: PropertySource, cells: list[SourceCell]) -> list[SourceCell]:
    """The cells that hold the value Lodge read, as the source writes it."""
    known, source_form = source.config.source_value(source.read_value)
    expected = source_form if known else source.read_value
    return [cell for cell in cells if same_value(cell.read_value, expected)]


def _mapping_rows(
    session: Session, table: DataTable, contribution: EntityTabularContribution
) -> list[dict[str, Any]]:
    identity = dict(contribution.identity_values or {})
    if not identity:
        return []
    return list(
        _rows_where(
            session,
            table,
            contribution.source_transaction_id,
            identity,
            limit=MAX_MAPPING_ROWS + 1,
            open_stream=open_row_stream,
        )
    )


class _SourceMeta:
    """Cached ``source_tables`` lookup for read-only checks during cell resolution."""

    def __init__(self, session: Session, project_id: uuid.UUID) -> None:
        self._session = session
        self._project_id = project_id
        self._rows: dict[uuid.UUID, Any] = {}
        self._loaded: set[uuid.UUID] = set()

    def load(self, ids: set[uuid.UUID]) -> None:
        missing = ids - self._loaded
        if not missing:
            return
        from backend.modules.ontology.source_writeback.readiness import source_tables

        self._rows.update(source_tables(self._session, self._project_id, missing))
        self._loaded |= missing

    def upstream_read_only(self, ids: set[uuid.UUID]) -> str | None:
        if not ids:
            return None
        from backend.modules.ontology.source_writeback.readiness import upstream_read_only

        self.load(ids)
        ro = upstream_read_only(self._rows.get(table_id) for table_id in ids)
        return ro.reason if ro is not None else None

    def all_targets_read_only(self, cells: list[SourceCell]) -> str | None:
        if not cells:
            return None
        from backend.modules.ontology.source_writeback.readiness import target_read_only

        self.load({cell.table.id for cell in cells})
        first: str | None = None
        for cell in cells:
            ro = target_read_only(self._rows.get(cell.table.id), cell.column)
            if ro is None:
                return None
            first = first or ro.reason
        return first


def _settle(
    source: PropertySource,
    candidates: list[SourceCell],
    *,
    declared: bool,
    meta: _SourceMeta,
) -> PropertySource:
    """Keep the candidate cells that hold the value Lodge read, or say why none can be written."""
    matching = _matching(source, candidates)
    if not matching:
        ro = meta.all_targets_read_only(candidates)
        if ro is not None:
            source.unwritable = ro
            return source
        shown = ", ".join(sorted({value_key(cell.read_value) or "(blank)" for cell in candidates}))
        source.unwritable = (
            f"The source cells for {source.property_name!r} hold {shown}, not the value Lodge "
            f"read ({value_key(source.read_value) or '(blank)'}). Declare how Lodge values map "
            "to source values in this mapping's write-back settings."
        )
        return source
    # Several matching columns of one row is a guess unless the mapping named the column.
    ambiguous = None if declared else _ambiguous(matching)
    if ambiguous is not None:
        ro = meta.all_targets_read_only(matching)
        source.unwritable = ro if ro is not None else ambiguous
        return source
    source.cells = matching
    return source


def _from_row_lineage(
    session: Session,
    lineage: Lineage,
    meta: _SourceMeta,
    entity: Entity,
    contribution: EntityTabularContribution,
    source: PropertySource,
    column: str,
) -> PropertySource | None:
    """Targets found through stored row lineage alone; ``None`` when no synced row feeds it.

    A derived table whose table-level lineage was never recorded still keeps
    the input rows of each of its rows. When those reach synced rows, the
    edit is written to the column of the same name there, or refused; only a
    value no synced row feeds is Lodge's own.
    """
    table = lineage.table(source.mapping.datatable_id)
    if table is None:
        return None
    rows = _mapping_rows(session, table, contribution)
    walk = _Walk(session, entity.project_id, open_stream=open_row_stream)
    found: list[tuple[DataTable, uuid.UUID | None, dict[str, Any]]] = []
    for row in rows[: MAX_MAPPING_ROWS + 1]:
        if _lineage_untraced(row):
            continue
        terminal, reason = walk.terminal_rows(row, None)
        if reason is not None:
            source.unwritable = reason
            return source
        found.extend(terminal)
    if not found:
        return None
    names = {column, source.property_name}
    columns: dict[uuid.UUID, tuple[str, ...]] = {}
    for synced, _snapshot, synced_row in found:
        same = tuple(sorted(name for name in names if name in synced_row))
        if same:
            columns[synced.id] = same
    if not columns:
        ro = meta.upstream_read_only({synced.id for synced, _, _ in found})
        source.unwritable = ro if ro is not None else UNTRACED_REASON
        return source
    return _settle(source, _cells_in_rows(session, found, columns), declared=False, meta=meta)


def _resolve_contribution(
    session: Session,
    lineage: Lineage,
    meta: _SourceMeta,
    entity: Entity,
    mapping: TabularOntologyMapping,
    contribution: EntityTabularContribution,
    property_name: str,
    column: str,
) -> PropertySource | None:
    """Where this contribution's value is written; ``None`` when it is Lodge's own."""
    settings = parse_settings(mapping.source_writeback)
    targets: Targets = property_targets(lineage, mapping, property_name, column, settings)
    read_value = (contribution.source_columns or {}).get(column)
    source = PropertySource(mapping, settings, property_name, read_value)
    if targets.lodge_owned:
        # No table-level lineage, but the rows may still say what built them.
        return _from_row_lineage(session, lineage, meta, entity, contribution, source, column)
    if targets.read_only == COMPUTED_REASON:
        return _no_cell(source, COMPUTED_REASON)
    if targets.read_only is not None:
        if targets.untraced:
            upstream_ids = {t.id for t in lineage.synced_upstream(mapping.datatable_id)}
            ro = meta.upstream_read_only(upstream_ids)
            source.unwritable = ro if ro is not None else UNTRACED_REASON
        else:
            source.unwritable = targets.read_only
        return source
    table = lineage.table(mapping.datatable_id)
    if table is None:
        source.unwritable = "The table this value was read from is no longer available."
        return source
    rows = _mapping_rows(session, table, contribution)
    if len(rows) > MAX_MAPPING_ROWS:
        source.unwritable = (
            f"More than {MAX_MAPPING_ROWS} rows match this record. "
            "Narrow the mapping before writing to its source."
        )
        return source
    if not rows:
        source.unwritable = (
            f"The row of {table.display_name!r} this value was read from is no longer stored."
        )
        return source
    if set(targets.columns) == {table.id}:
        snapshot = contribution.source_transaction_id
        columns = _snapshot_columns(session, table, snapshot)
        candidates = [
            SourceCell(table, snapshot, row, name, columns)
            for row in rows
            for name in targets.columns[table.id]
        ]
    else:
        walk = _Walk(session, entity.project_id, open_stream=open_row_stream)
        found: list[tuple[DataTable, uuid.UUID | None, dict[str, Any]]] = []
        for row in rows:
            terminal, reason = walk.terminal_rows(row, set(targets.columns))
            if reason is not None:
                source.unwritable = reason
                return source
            found.extend(terminal)
        candidates = _cells_in_rows(session, found, targets.columns)
        if not candidates:
            names = ", ".join(
                sorted(
                    walk.tables[table_id].display_name  # type: ignore[union-attr]
                    if walk.tables.get(table_id) is not None
                    else str(table_id)
                    for table_id in targets.columns
                )
            )
            return _no_cell(source, f"No row of {names} feeds this record's {property_name!r}.")
    return _settle(source, candidates, declared=targets.declared, meta=meta)


def deciding_sources(sources: list[PropertySource]) -> list[PropertySource]:
    """A source that does hold the value takes the edit; the others have no say in it."""
    return [source for source in sources if not source.unsourced] or sources


def property_sources(
    session: Session, entity: Entity, property_names: list[str]
) -> dict[str, list[PropertySource]]:
    """Each source-backed property among ``property_names``, by property.

    A property no active mapping maps on this entity is absent: it is Lodge's
    own and has nowhere else to be written.
    """
    from backend.modules.ontology.entity_ledger.store import logical_entity_ids

    # A branch working copy keeps the Main record's contributions under that record's id.
    ids = {entity.id, *logical_entity_ids(session, [entity]).values()}
    contributions = session.exec(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.entity_id).in_(ids),
            col(EntityTabularContribution.relationship_id).is_(None),
            col(EntityTabularContribution.error).is_(None),
            branch_scope_clause(EntityTabularContribution),
        )
    ).all()
    mappings: dict[uuid.UUID, TabularOntologyMapping | None] = {}
    resolved: dict[str, list[PropertySource]] = {}
    lineage = Lineage(session, entity.project_id, entity.tenant_id)
    meta = _SourceMeta(session, entity.project_id)
    for contribution in contributions:
        if contribution.mapping_id not in mappings:
            mapping = visible_scoped_row_or_none(
                session, TabularOntologyMapping, contribution.mapping_id
            )
            mappings[contribution.mapping_id] = (
                mapping if mapping is not None and mapping.status == "active" else None
            )
        mapping = mappings[contribution.mapping_id]
        if mapping is None:
            continue
        for name in property_names:
            column = _mapped_column(mapping, name)
            if column is None or is_internal_column(column):
                continue
            found = _resolve_contribution(
                session, lineage, meta, entity, mapping, contribution, name, column
            )
            if found is not None:
                resolved.setdefault(name, []).append(found)
    return {name: deciding_sources(sources) for name, sources in resolved.items()}


__all__ = [
    "MAX_LINEAGE_DEPTH",
    "MAX_LINEAGE_ROWS",
    "PropertySource",
    "SourceCell",
    "deciding_sources",
    "property_sources",
    "same_value",
]
