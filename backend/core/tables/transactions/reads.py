"""Read helpers for DataTable transaction blobs."""

from __future__ import annotations

import uuid
from typing import Optional

import pandas as pd
from sqlmodel import Session, select

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.storage.parquet import ParquetIOError, read_parquet_blob
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.types import TransactionCommitError
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction


def read_transaction_rows(
    session: Session,
    transaction_id: uuid.UUID,
    *,
    limit: Optional[int] = None,
) -> pd.DataFrame:
    """Read a transaction's Parquet blob back into a DataFrame.

    Rows and columns the ambient reader may not see are removed; ``limit``
    counts the rows that remain."""
    tx = session.get(DataTableTransaction, transaction_id)
    if tx is None:
        raise TransactionCommitError(f"Transaction {transaction_id} not found.")

    datatable = session.get(DataTable, tx.datatable_id)
    if datatable is None:
        raise TransactionCommitError(f"DataTable {tx.datatable_id} not found.")

    governor = ReadGovernor.for_schemas(session, datatable, [tx.schema_snapshot])[0]
    if tx.iceberg_snapshot_id is not None or tx.parquet_object_key.startswith("iceberg://"):
        from backend.core.tables.iceberg.reader import read_iceberg_arrow

        try:
            table = read_iceberg_arrow(
                project_id=datatable.project_id,
                datatable_id=datatable.id,
                tenant_id=datatable.tenant_id,
                snapshot_id=tx.iceberg_snapshot_id,
                row_cap=limit,
                governor=governor,
            )
        except Exception as exc:
            raise TransactionCommitError("Iceberg read failed; see server logs.") from exc
        return table.to_pandas()

    data_file = session.exec(
        select(DataTableFile).where(
            DataTableFile.datatable_id == datatable.id,
            DataTableFile.parquet_object_key == tx.parquet_object_key,
        )
    ).first()
    if data_file is not None and governor.skips(data_file):
        return pd.DataFrame()
    # A blob that may hold rows the reader cannot see is read whole, so the
    # limit applies after those rows are removed.
    exact = data_file is None or governor.counts_are_exact(data_file)
    try:
        with datatable_storage_scope(datatable.tenant_id):
            frame = read_parquet_blob(tx.parquet_object_key, limit=limit if exact else None)
    except ParquetIOError as exc:
        raise TransactionCommitError(str(exc)) from exc
    frame = governor.apply_frame(frame)
    return frame if limit is None else frame.head(limit)


__all__ = ["read_transaction_rows"]
