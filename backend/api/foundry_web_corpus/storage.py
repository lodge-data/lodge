"""Storage health helpers for the private web-corpus foundry API."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.tables.transactions.common import datatable_object_prefix
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.models.web_corpus import WebCorpusDataTable
from backend.modules.object_storage.factory import get_object_storage


def datatable_storage_counts(session: Session, corpus_id: uuid.UUID) -> dict[str, int]:
    rows = session.exec(
        select(WebCorpusDataTable, DataTable, DataTableTransaction)
        .outerjoin(DataTable, col(WebCorpusDataTable.datatable_id) == col(DataTable.id))
        .outerjoin(
            DataTableTransaction,
            col(DataTable.live_transaction_id) == col(DataTableTransaction.id),
        )
        .where(WebCorpusDataTable.corpus_id == corpus_id)
        .where(WebCorpusDataTable.status == "materialized")
    ).all()
    counts = {"available": 0, "missing": 0}
    for _mapping, table, transaction in rows:
        status, _error = table_storage_status(session, table, transaction)
        if status == "available":
            counts["available"] += 1
        else:
            counts["missing"] += 1
    return counts


def table_storage_status(
    session: Session,
    table: DataTable | None,
    transaction: DataTableTransaction | None,
) -> tuple[str, str | None]:
    """Report whether a materialized table's rows are actually retrievable.

    For native tables the rows live across every active ``data_table_files``
    row, so availability means "every active data blob is present". Checking
    only ``transaction.parquet_object_key`` would report ``available`` for an
    append-built table that still has its newest batch but lost an earlier
    one — precisely the table this signal exists to catch."""
    if table is None:
        return "missing_table", "DataTable row is missing"
    if table.live_transaction_id is None:
        return "missing_transaction", "DataTable has no live transaction"
    if transaction is None:
        return "missing_transaction", "Live transaction row is missing"
    if table.storage_format == STORAGE_FORMAT_ICEBERG:
        # Iceberg data lives in the catalog warehouse, not at a stat-able blob
        # key (``parquet_object_key`` is an ``iceberg://`` sentinel). A live
        # transaction pinned to a real snapshot means the catalog owns the data.
        if transaction.iceberg_snapshot_id is None:
            return "missing_blob", "Live iceberg transaction has no snapshot"
        return "available", None

    active_data_files = session.scalars(
        select(DataTableFile)
        .where(col(DataTableFile.datatable_id) == table.id)
        .where(col(DataTableFile.end_transaction_id).is_(None))
        .where(col(DataTableFile.content) == CONTENT_DATA)
    ).all()
    storage = get_object_storage()
    if not active_data_files:
        # No file rows at all: fall back to the live transaction's own blob.
        # Tables committed before file-as-first-class have no DataTableFile
        # rows, and for those the snapshot blob IS the table.
        if not storage.exists(transaction.parquet_object_key):
            return "missing_blob", "Live parquet object is missing"
        return "available", None

    # One prefix listing, not one HEAD per file. An uncompacted append-built
    # table can carry hundreds of active files, and this backs a list endpoint
    # that renders up to 30 tables at once — per-file existence checks would
    # turn a single page load into thousands of object-storage round trips.
    present = set(storage.list(datatable_object_prefix(table.project_id, table.id)))
    for data_file in active_data_files:
        if not data_file.parquet_object_key:
            return "missing_blob", f"Active file {data_file.id} has no parquet key"
        if data_file.parquet_object_key not in present:
            return "missing_blob", f"Active parquet object is missing ({data_file.id})"
    return "available", None
