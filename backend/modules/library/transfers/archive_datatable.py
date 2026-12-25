"""Archive one complete data table at its current version, or refuse it entirely."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.governor import CompleteCopyRefused
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.tables.data_tables import DataTable
from backend.modules.library.transfers.admission import COMPLETE_TABLE_REFUSED
from backend.modules.library.transfers.archive_io import ArchiveWriter


def export_datatable(
    session: Session, user: AuthUser, table: DataTable, base: str, writer: ArchiveWriter
) -> frozenset[uuid.UUID]:
    """Write ``table.json`` and every row to ``rows.parquet``; return the rows' requirements.

    The selection pins the live version and refuses instead of omitting a row or
    column the viewer cannot export. Rows stream batch by batch into the archive.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    columns = [
        str(column["name"])
        for column in table.columns
        if not is_internal_column(str(column["name"]))
    ]
    captured: set[uuid.UUID] = set()
    rows = 0
    try:
        with open_governed_table_selection(
            session, table, user, operation="export", complete=True
        ) as selection:
            schema = pa.schema([selection.physical_schema.field(name) for name in columns])
            with writer.sink(base + "/rows.parquet") as sink:
                with pq.ParquetWriter(sink, schema, compression="zstd") as parquet:
                    for batch in selection:
                        writer.checkpoint()
                        parquet.write_table(batch.values.select(columns).cast(schema))
                        rows += batch.values.num_rows
                        captured |= batch.tuple_ids
                        captured |= batch.operation_tuple_ids.get("export", frozenset())
    except CompleteCopyRefused as exc:
        raise HTTPException(403, COMPLETE_TABLE_REFUSED) from exc
    except PermissionError as exc:
        raise HTTPException(404, "Item not found") from exc
    writer.json(
        base + "/table.json",
        {
            "name": table.display_name,
            "version": str(table.live_transaction_id) if table.live_transaction_id else None,
            "row_count": rows,
            "columns": [column for column in table.columns if str(column["name"]) in columns],
            "rows": "rows.parquet",
        },
    )
    return frozenset(captured)
