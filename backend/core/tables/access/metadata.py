"""Viewer-safe table metadata; exact visible totals are requested separately."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.tables.access.governor import ReadGovernor
from backend.models.tables.data_tables import DataTableRead


def table_metadata(
    session: Session,
    table: Any,
    *,
    governor: ReadGovernor | None = None,
    include_counts: bool = False,
    include_columns: bool = True,
) -> DataTableRead:
    """Expose only cleared columns, and never label a stored population as visible."""
    governor = governor or ReadGovernor.for_table(session, table)
    read = DataTableRead.model_validate(table)
    names = governor.visible_columns([column["name"] for column in read.columns])
    allowed = {name.casefold() for name in names}
    read.columns = [column for column in read.columns if column["name"].casefold() in allowed]
    read.column_count = len(read.columns)
    if read.expected_schema is not None:
        read.expected_schema = [
            column
            for column in read.expected_schema
            if str(column.get("name", "")).casefold() in allowed
        ]
    if read.schema_overrides is not None:
        read.schema_overrides = {
            name: value
            for name, value in read.schema_overrides.items()
            if name.casefold() in allowed
        }
    if not include_columns:
        read.columns = []
        read.expected_schema = None
        read.schema_overrides = None
    if governor.unrestricted:
        return read
    read.row_count = None
    read.content_hash = None
    if include_counts:
        if (
            not table.live_transaction_id
            and not table.archived_parquet_key
            and table.row_count == 0
        ):
            read.row_count = 0
            return read
        from backend.core.tables.storage.tiered_read import open_row_stream

        with open_row_stream(session, table) as stream:
            read.row_count = stream.row_count
    return read
