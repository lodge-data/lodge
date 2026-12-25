"""Batched row-lineage traversal for source write-back cell resolution.

Split out of ``cells.py`` to keep both modules compact and to batch per-depth
row lookups by ``(table_id, snapshot_id)`` so each snapshot is opened once per
BFS hop rather than once per referenced row.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
)
from backend.core.tables.storage.row_scan import ExactEqualityPredicate
from backend.core.tables.storage.tiered_read import open_row_stream
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import _json_safe_scalar

#: Lineage steps followed from a mapping row before giving up. Real chains are
#: a handful of transforms; a longer one is almost certainly a cycle.
MAX_LINEAGE_DEPTH = 10
#: Input rows read while following one value's lineage.
MAX_LINEAGE_ROWS = 400


def _resolve_open_stream(open_stream: Any) -> Any:
    if open_stream is not None:
        return open_stream
    cells_mod = sys.modules.get("backend.modules.ontology.source_writeback.cells")
    if cells_mod is not None and hasattr(cells_mod, "open_row_stream"):
        return cells_mod.open_row_stream
    return open_row_stream


def _rows_where(
    session: Session,
    table: DataTable,
    transaction_id: uuid.UUID | None,
    equals: Mapping[str, Any],
    *,
    limit: int,
    open_stream: Any = None,
) -> Iterator[dict[str, Any]]:
    """Rows of one snapshot whose ``equals`` columns hold those values, at most ``limit``."""
    predicates = {
        column: ExactEqualityPredicate(_json_safe_scalar(value), _json_safe_scalar)
        for column, value in equals.items()
    }
    found = 0
    stream_opener = _resolve_open_stream(open_stream)
    with stream_opener(
        session,
        table,
        transaction_id=transaction_id,
        include_internal_columns=True,
        row_filter=predicates,
    ) as stream:
        for batch in stream.iter_batches():
            for row in batch:
                yield {name: _json_safe_scalar(value) for name, value in row.items()}
                found += 1
                if found >= limit:
                    return


def _rows_by_ids(
    session: Session,
    table: DataTable,
    transaction_id: uuid.UUID | None,
    row_ids: Sequence[str],
    *,
    open_stream: Any = None,
) -> dict[str, dict[str, Any]]:
    """Read rows matching ``row_ids`` from one snapshot in a single stream pass."""
    unique_ids = list(dict.fromkeys(row_ids))
    if not unique_ids:
        return {}
    if len(unique_ids) == 1:
        rows = list(
            _rows_where(
                session,
                table,
                transaction_id,
                {INTERNAL_ROW_ID_COLUMN: unique_ids[0]},
                limit=1,
                open_stream=open_stream,
            )
        )
        return {unique_ids[0]: rows[0]} if rows else {}
    normalized_to_raw = {_json_safe_scalar(row_id): row_id for row_id in unique_ids}
    wanted = set(normalized_to_raw)
    matched: dict[str, dict[str, Any]] = {}

    def _matches_any(value: Any) -> bool:
        return _json_safe_scalar(value) in wanted

    stream_opener = _resolve_open_stream(open_stream)
    with stream_opener(
        session,
        table,
        transaction_id=transaction_id,
        include_internal_columns=True,
        row_filter={INTERNAL_ROW_ID_COLUMN: _matches_any},
    ) as stream:
        for batch in stream.iter_batches():
            for row in batch:
                normalized_row = {name: _json_safe_scalar(value) for name, value in row.items()}
                key = normalized_row.get(INTERNAL_ROW_ID_COLUMN)
                raw_id = normalized_to_raw.get(key)
                if raw_id is not None and raw_id not in matched:
                    matched[raw_id] = normalized_row
                    if len(matched) >= len(unique_ids):
                        return matched
    return matched


def _lineage_refs(row: Mapping[str, Any]) -> list[tuple[uuid.UUID, uuid.UUID | None, str]]:
    raw = row.get(INTERNAL_ROW_SOURCES_COLUMN)
    if not isinstance(raw, str) or not raw:
        return []
    try:
        stored = json.loads(raw)
    except ValueError:
        return []
    refs: list[tuple[uuid.UUID, uuid.UUID | None, str]] = []
    for ref in stored.get("rows") or [] if isinstance(stored, dict) else []:
        if not (isinstance(ref, list) and len(ref) == 3 and isinstance(ref[2], str)):
            continue
        try:
            table_id = uuid.UUID(str(ref[0]))
            snapshot = uuid.UUID(str(ref[1])) if ref[1] else None
        except ValueError:
            continue
        refs.append((table_id, snapshot, ref[2]))
    return refs


def _lineage_untraced(row: Mapping[str, Any]) -> bool:
    raw = row.get(INTERNAL_ROW_SOURCES_COLUMN)
    try:
        stored = json.loads(raw) if isinstance(raw, str) and raw else None
    except ValueError:
        return True
    return not isinstance(stored, dict) or "untraced" in stored or not stored.get("rows")


class _Walk:
    """Breadth-first walk of stored row lineage down to declared synced tables."""

    def __init__(
        self, session: Session, project_id: uuid.UUID, *, open_stream: Any = None
    ) -> None:
        self.session = session
        self.project_id = project_id
        self.open_stream = open_stream
        self.tables: dict[uuid.UUID, DataTable | None] = {}
        self.read = 0

    def table(self, table_id: uuid.UUID) -> DataTable | None:
        if table_id not in self.tables:
            table = visible_scoped_row_or_none(self.session, DataTable, table_id)
            self.tables[table_id] = (
                table if table is not None and table.project_id == self.project_id else None
            )
        return self.tables[table_id]

    def terminal_rows(
        self, start: Mapping[str, Any], targets: set[uuid.UUID] | None
    ) -> tuple[list[tuple[DataTable, uuid.UUID | None, dict[str, Any]]], str | None]:
        """Rows of ``targets`` (or of any synced table, when ``None``) the row was built from."""
        if _lineage_untraced(start):
            return [], "This record's table does not store which input rows built it."
        frontier: list[Mapping[str, Any]] = [start]
        seen: set[tuple[uuid.UUID, str]] = set()
        found: list[tuple[DataTable, uuid.UUID | None, dict[str, Any]]] = []
        for _depth in range(MAX_LINEAGE_DEPTH):
            ordered_refs: list[tuple[DataTable, uuid.UUID | None, str]] = []
            batches: dict[tuple[uuid.UUID, uuid.UUID | None], list[str]] = defaultdict(list)
            tables_by_key: dict[tuple[uuid.UUID, uuid.UUID | None], DataTable] = {}
            for row in frontier:
                for table_id, snapshot, row_id in _lineage_refs(row):
                    if (table_id, row_id) in seen:
                        continue
                    seen.add((table_id, row_id))
                    table = self.table(table_id)
                    if table is None:
                        continue
                    if self.read >= MAX_LINEAGE_ROWS:
                        return [], (
                            f"This value was built from more than {MAX_LINEAGE_ROWS} input rows; "
                            "Lodge writes back only values traced to a bounded set of cells."
                        )
                    self.read += 1
                    ordered_refs.append((table, snapshot, row_id))
                    batch_key = (table.id, snapshot)
                    batches[batch_key].append(row_id)
                    tables_by_key[batch_key] = table
            fetched: dict[tuple[uuid.UUID, uuid.UUID | None], dict[str, dict[str, Any]]] = {}
            for batch_key, row_ids in batches.items():
                table = tables_by_key[batch_key]
                fetched[batch_key] = _rows_by_ids(
                    self.session,
                    table,
                    batch_key[1],
                    row_ids,
                    open_stream=self.open_stream,
                )
            following: list[Mapping[str, Any]] = []
            for table, snapshot, row_id in ordered_refs:
                matched_row = fetched[(table.id, snapshot)].get(row_id)
                if matched_row is None:
                    return [], (
                        f"An input row of {table.display_name!r} this value was built from "
                        "is no longer stored. Re-run the steps that build this table, "
                        "then retry."
                    )
                if (
                    (table.id in targets)
                    if targets is not None
                    else (table.connector_config_id is not None)
                ):
                    found.append((table, snapshot, matched_row))
                elif table.connector_config_id is None:
                    following.append(matched_row)
            if not following:
                return found, None
            frontier = following
        return [], "This value's lineage is deeper than Lodge follows for a write-back."


__all__ = [
    "MAX_LINEAGE_DEPTH",
    "MAX_LINEAGE_ROWS",
    "_Walk",
    "_lineage_refs",
    "_lineage_untraced",
    "_rows_by_ids",
    "_rows_where",
]
