"""Repair inferred scalar metadata only from complete, compatible table data."""

from __future__ import annotations

from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb.arrow_null_stream import _parquet, _visible_nulls
from backend.core.tables.duckdb.arrow_nulls import (
    parquet_column_is_all_null,
    unify_schemas_with_nulls,
)
from backend.core.tables.duckdb.arrow_schema import _schema_from_datatable
from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable


def _is_text(dtype: pa.DataType) -> bool:
    return pa.types.is_string(dtype) or pa.types.is_large_string(dtype)


def _eligible(table: DataTable) -> set[str]:
    declared = _schema_from_datatable(table)
    pinned = {str(name).casefold() for name in (table.schema_overrides or {})}
    return {
        field.name
        for field in declared
        if not field.name.startswith("__")
        and field.name.casefold() not in pinned
        and not _is_text(field.type)
    }


def text_candidates_for_frame(table: DataTable, frame: pd.DataFrame) -> set[str]:
    """Find incoming text that conflicts with a non-pinned scalar declaration."""
    if table.storage_format != STORAGE_FORMAT_NATIVE:
        return set()
    return {
        name
        for name in _eligible(table)
        if name in frame.columns and pd.api.types.infer_dtype(frame[name], skipna=True) == "string"
    }


def text_candidates_for_parquet(table: DataTable, path: Any) -> set[str]:
    """Find scalar declarations contradicted by populated compacted text."""
    with pq.ParquetFile(path) as parquet:
        schema = parquet.schema_arrow
        return {
            name
            for name in _eligible(table)
            if name in schema.names
            and _is_text(schema.field(name).type)
            and not parquet_column_is_all_null(parquet, name)
        }


def reconcile_text_columns(
    session: Session, table: DataTable, candidates: set[str], *, incoming_text: bool
) -> list[dict[str, Any]]:
    """Prove every live value is compatible before changing registered types.

    The caller holds the table write lock and commits the returned columns in
    the ordinary transaction. Complete access prevents hidden values from
    influencing a global metadata change made by a partially cleared reader.
    """
    columns = list(table.columns or [])
    candidates = candidates & _eligible(table)
    # System maintenance has no person whose complete access can be checked.
    # Do not let a background upload or compaction reveal hidden values by
    # changing a globally visible schema on that basis.
    if not candidates or get_access_principal() is None:
        return columns
    governor = ReadGovernor.for_complete_copy(session, table)
    names = sorted(candidates)
    schemas: list[pa.Schema] = []
    nulls: list[dict[str, bool]] = []
    try:
        with open_datatable_arrow_stream(session, table, governor=governor) as stream:
            for index, file in enumerate(stream._data_files or []):
                with _parquet(stream, index) as parquet:
                    schema = parquet.schema_arrow
                    schemas.append(
                        pa.schema([schema.field(name) for name in names if name in schema.names])
                    )
                    nulls.append(
                        _visible_nulls(file, stream._delete_positions, governor, parquet, names)
                    )
        if incoming_text:
            schemas.append(pa.schema([(name, pa.string()) for name in names]))
            nulls.append({name: False for name in names})
        if not schemas:
            return columns
        unified = unify_schemas_with_nulls(schemas, lambda i, name: nulls[i][name])
    except pa.ArrowTypeError as exc:
        raise ValueError(f"Cannot reconcile incompatible non-null column types: {exc}") from exc
    corrected = {
        name
        for name in names
        if name in unified.names
        and _is_text(unified.field(name).type)
        and any(not entry[name] for entry in nulls)
    }
    return [
        {**column, "type": "TEXT"} if column.get("name") in corrected else column
        for column in columns
    ]


def record_reconciled_schema(session: Session, table: DataTable, columns: list[dict]) -> None:
    """Keep operator-visible schema history and drift events with the write."""
    from backend.modules.schema_history import (
        emit_drift_event_if_drifted,
        record_schema_snapshot_if_changed,
    )

    record_schema_snapshot_if_changed(
        session, datatable_id=table.id, tenant_id=table.tenant_id, columns=columns
    )
    emit_drift_event_if_drifted(session, table=table, observed_schema=columns)
