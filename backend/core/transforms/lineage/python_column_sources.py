"""Explicit Python expression dependencies stored with the output snapshot schema."""

from __future__ import annotations

import json
import math
import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.tables.ingestion.column_schema import sanitize_and_deduplicate_columns
from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.lineage.input_snapshots import snapshots_by_table
from backend.models.tables.transactions import DataTableTransaction

COLUMN_SOURCES = "__lodge_column_sources"


def _table_id(ref: Any, snapshots) -> uuid.UUID:
    """The table a reference names, by input name (as row sources do) or by id."""
    if isinstance(ref, dict) and set(ref) == {"input", "column"}:
        snapshot = snapshots.get(str(ref["input"]))
        if snapshot is None:
            raise TransformExecutionError("Column evidence names an unread source snapshot")
        return snapshot[0]
    if not isinstance(ref, dict) or set(ref) != {"table_id", "column"}:
        raise TransformExecutionError("Column evidence requires a table and column")
    try:
        return uuid.UUID(str(ref["table_id"]))
    except ValueError as exc:
        raise TransformExecutionError("Column evidence names an invalid table") from exc


def split_column_sources(session, frame, snapshots) -> tuple[Any, dict]:
    """Union declared dependencies; validate them against the inputs actually read.

    These describe expressions across rows, like SQL column dependencies. Exact
    cell references continue to use __lodge_lineage and are never collapsed here.
    """
    if COLUMN_SOURCES not in frame.columns:
        return frame, {}
    declarations = frame[COLUMN_SOURCES].tolist()
    frame = frame.drop(columns=[COLUMN_SOURCES])
    if len(set(frame.columns)) != len(frame.columns):
        raise TransformExecutionError("Column evidence requires distinct output column names")
    output_names = dict(zip(
        frame.columns, sanitize_and_deduplicate_columns(list(frame.columns)), strict=True
    ))
    allowed = snapshots_by_table(snapshots)
    dependencies: dict[str, set[tuple[uuid.UUID, str]]] = {}
    for value in declarations:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError as exc:
                raise TransformExecutionError("Column evidence must be valid JSON") from exc
        if not isinstance(value, dict):
            raise TransformExecutionError("Column evidence must name output columns")
        for output, refs in value.items():
            if output not in output_names or not isinstance(refs, list):
                raise TransformExecutionError("Column evidence names an invalid output column")
            targets = dependencies.setdefault(output_names[output], set())
            for ref in refs:
                table_id = _table_id(ref, snapshots)
                if table_id not in allowed or allowed[table_id] is None:
                    raise TransformExecutionError("Column evidence names an unread source snapshot")
                if not isinstance(ref["column"], str):
                    raise TransformExecutionError("Column evidence requires a source column name")
                targets.add((table_id, ref["column"]))
    referenced = {table for refs in dependencies.values() for table, _ in refs}
    versions = {
        version.id: version
        for version in session.exec(
            select(DataTableTransaction).where(
                col(DataTableTransaction.id).in_([allowed[table] for table in referenced])
            )
        ).all()
    } if referenced else {}
    schemas = {}
    for table in referenced:
        version = versions.get(allowed[table])
        if version is None or version.datatable_id != table:
            raise TransformExecutionError("Column evidence source snapshot is unavailable")
        schemas[table] = {column["name"] for column in version.schema_snapshot or []}
    for refs in dependencies.values():
        if any(column not in schemas[table] for table, column in refs):
            raise TransformExecutionError("Column evidence names an unknown source column")
    return frame, {
        output: [{"table_id": str(table), "column": column} for table, column in sorted(refs)]
        for output, refs in dependencies.items()
    }
