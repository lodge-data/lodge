"""Copy-on-write upsert commits for DataTable transactions."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.access.files import declare_access_column
from backend.core.tables.duckdb import BlobUnavailableError, _load_delete_positions
from backend.core.tables.ingestion.column_schema import (
    rows_with_table_row_ids,
    table_keeps_row_ids,
)
from backend.core.tables.storage.parquet import ParquetIOError, write_parquet_blob
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.commits import commit_snapshot
from backend.core.tables.transactions.common import (
    _acquire_datatable_write_lock,
    _active_logical_row_count,
    _advance_branch_head,
    _assert_datatable_write_scope,
    _branch_owned_datatable_for_write,
    _build_delete_file_key,
    _build_transaction_key,
    _ensure_stats_row,
    _find_existing_transaction,
    _publish_live_datatable_materialized,
    _register_data_file,
    _resolve_target_branch,
    _to_committed_transaction,
)
from backend.core.tables.transactions.compaction import _maybe_enqueue_compaction
from backend.core.tables.transactions.staging import (
    StagedUpsert,
    StagedWriteStale,
    require_staged_target,
)
from backend.core.tables.transactions.types import CommittedTransaction, TransactionCommitError
from backend.core.tables.transactions.upsert_key_cache import (
    build_file_key_index,
    file_key_index_cache,
)
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.files import (
    CONTENT_DATA,
    CONTENT_DELETE,
    DataTableFile,
)
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_UPSERT,
    DataTableTransaction,
)

logger = logging.getLogger(__name__)


def _active_files(
    session: Session, *, datatable_id: uuid.UUID, content: str = CONTENT_DATA
) -> list[DataTableFile]:
    """Return the table's active data (or delete) files in a stable order."""
    return list(
        session.scalars(
            select(DataTableFile)
            .where(
                DataTableFile.datatable_id == datatable_id,
                col(DataTableFile.end_transaction_id).is_(None),
                DataTableFile.content == content,
            )
            .order_by(col(DataTableFile.file_order), col(DataTableFile.id))
        ).all()
    )


def _active_data_files(session: Session, *, datatable_id: uuid.UUID) -> list[DataTableFile]:
    return _active_files(session, datatable_id=datatable_id)


def _active_delete_files(session: Session, *, datatable_id: uuid.UUID) -> list[DataTableFile]:
    return _active_files(session, datatable_id=datatable_id, content=CONTENT_DELETE)


def _delete_positions_for_files(
    active: list[tuple[uuid.UUID, str]],
    *,
    datatable_id: uuid.UUID,
    incoming_keys: set[Any],
    key_columns: list[str],
    delete_files: Sequence[DataTableFile] = (),
    cancellation_check: Callable[[], None] | None = None,
) -> dict[uuid.UUID, list[int]]:
    """Return live positions in ``active`` files whose key columns match incoming rows.

    Positions the active ``delete_files`` already remove are no longer in the
    table, so they are not deleted again: a delete file must name each removed
    row once, because the table's row count is data rows minus delete rows.
    Re-upserting the same keys used to mark every earlier, already-deleted copy
    again, and the recorded count dropped by one per stale copy. The delete
    files are read only once some incoming key matched an existing row.

    Pure object-storage work: callers pass the ``(file id, parquet key)`` pairs
    so this can run with no database transaction open (see ``staging``).
    """
    from backend.core.tables.storage.parquet import (
        ParquetIOError,
        read_parquet_blob_as_arrow,
    )

    key_tuple = tuple(key_columns)
    out: dict[uuid.UUID, list[int]] = {}
    already_deleted: Mapping[uuid.UUID, Any] | None = None
    for file_id, parquet_object_key in active:
        if cancellation_check is not None:
            cancellation_check()
        # File contents are immutable per id, so decoded keys are cached
        # process-wide across commits; see the upsert_key_cache module
        # docstring for the correctness argument. The active-file list is
        # always read fresh, so ended files simply stop being consulted.
        index = file_key_index_cache.get(file_id, key_tuple)
        if index is None:
            # Decode ONLY the key columns. Positions are row ordinals, which
            # column projection preserves, and this loop used to decode every
            # active file in full -- on a table whose rows carry ~1MB of
            # fetched HTML that meant re-decoding gigabytes per 32-row
            # commit, and it is what drove the worker to a 9GB OOM mid-crawl.
            try:
                arrow_table = read_parquet_blob_as_arrow(parquet_object_key, columns=key_columns)
            except ParquetIOError:
                # Distinguish "missing key column" (a schema contract
                # violation this function has always reported precisely)
                # from transport failures: read the schema-bearing decode
                # with no projection only when projection failed.
                arrow_table = read_parquet_blob_as_arrow(parquet_object_key)
            missing = [k for k in key_columns if k not in arrow_table.column_names]
            if missing:
                raise TransactionCommitError(
                    f"DataTable {datatable_id} active file {file_id} is missing "
                    f"upsert key columns {missing}; cannot upsert."
                )
            index = build_file_key_index(
                [arrow_table[k].to_pylist() for k in key_columns],
                cancellation_check=cancellation_check,
            )
            file_key_index_cache.put(file_id, key_tuple, index)
        positions = index.positions_for(incoming_keys)
        if positions and delete_files:
            if already_deleted is None:
                already_deleted = _load_delete_positions(list(delete_files))
            removed = already_deleted.get(file_id)
            if removed is not None and len(removed):
                # ``removed`` is sorted and unique (see load_delete_positions).
                candidates = np.asarray(positions, dtype=np.int64)
                at = np.searchsorted(removed, candidates)
                hit = (at < len(removed)) & (
                    removed[np.minimum(at, len(removed) - 1)] == candidates
                )
                positions = candidates[~hit].tolist()
        if positions:
            out[file_id] = positions
    return out


def _compute_delete_positions(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    incoming_keys: set[Any],
    key_columns: list[str],
    cancellation_check: Callable[[], None] | None = None,
) -> dict[uuid.UUID, list[int]]:
    """Return live active-file row positions whose key columns match incoming rows."""
    active = [
        (f.id, f.parquet_object_key) for f in _active_data_files(session, datatable_id=datatable_id)
    ]
    return _delete_positions_for_files(
        active,
        datatable_id=datatable_id,
        incoming_keys=incoming_keys,
        key_columns=key_columns,
        delete_files=_active_delete_files(session, datatable_id=datatable_id),
        cancellation_check=cancellation_check,
    )


def _incoming_key_set(df: pd.DataFrame, effective_key: list[str]) -> set[Any]:
    if len(effective_key) == 1:
        return set(df[effective_key[0]].tolist())
    return set(tuple(row) for row in df[effective_key].itertuples(index=False, name=None))


def _write_delete_file(
    *,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    transaction_id: uuid.UUID,
    delete_positions: dict[uuid.UUID, list[int]],
) -> str | None:
    if not delete_positions:
        return None

    delete_records = [
        {"file_id": str(file_id), "pos": pos}
        for file_id, positions in delete_positions.items()
        for pos in positions
    ]
    delete_df = pd.DataFrame(delete_records)
    delete_key = _build_delete_file_key(project_id, datatable_id, transaction_id)
    try:
        write_parquet_blob(delete_df, delete_key)
    except ParquetIOError as exc:
        raise TransactionCommitError(str(exc)) from exc
    return delete_key


def commit_upsert(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    df: pd.DataFrame,
    schema_snapshot: list[dict],
    idempotency_key: str,
    key_columns: Optional[list[str]] = None,
    committed_by: Optional[uuid.UUID] = None,
    message: Optional[str] = None,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    snapshot_on_missing_files: bool = False,
    cancellation_check: Callable[[], None] | None = None,
    staged: StagedUpsert | None = None,
) -> CommittedTransaction:
    """Commit an upsert transaction via copy-on-write position-delete files.

    ``staged`` carries blobs and delete positions written before this
    transaction opened (see ``staging``); the commit then does no object
    storage I/O. It is honored only while the table's active files are
    exactly the ones the stage was computed against; otherwise
    ``StagedWriteStale`` asks the caller to stage again.
    """
    if cancellation_check is not None:
        cancellation_check()
    dt = visible_scoped_row_or_none(session, DataTable, datatable_id)
    if dt is None:
        raise TransactionCommitError(f"DataTable {datatable_id} not found.")
    dt = _branch_owned_datatable_for_write(session, dt, action="upsert rows into it")
    _assert_datatable_write_scope(dt)
    schema_snapshot = declare_access_column(schema_snapshot, df)
    _acquire_datatable_write_lock(session, dt.id)

    effective_key = key_columns or dt.pk_columns
    if not effective_key:
        raise TransactionCommitError(
            f"commit_upsert requires key_columns (or DataTable.pk_columns "
            f"set). DataTable {datatable_id} has neither."
        )

    missing = [k for k in effective_key if k not in df.columns]
    if missing:
        raise TransactionCommitError(f"Incoming frame missing upsert key column(s) {missing}.")

    # Dedup against the table actually being written; inside a branch that is
    # the working copy, not the Main row the caller named.
    existing = _find_existing_transaction(
        session,
        datatable_id=dt.id,
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        logger.info(
            "commit_upsert dedup hit: datatable=%s idempotency_key=%s -> tx=%s",
            datatable_id,
            idempotency_key,
            existing.id,
        )
        return _to_committed_transaction(existing)

    if dt.storage_format == STORAGE_FORMAT_ICEBERG:
        from backend.core.tables.transactions.iceberg_commits import (
            commit_iceberg,
            iceberg_upsert_schema,
        )

        df, schema_snapshot = iceberg_upsert_schema(dt, df, schema_snapshot)
        committed = commit_iceberg(
            session,
            dt=dt,
            df=df,
            transaction_type=TRANSACTION_TYPE_UPSERT,
            schema_snapshot=schema_snapshot,
            idempotency_key=idempotency_key,
            key_columns=effective_key,
            committed_by=committed_by,
            message=message,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )
        if cancellation_check is not None:
            cancellation_check()
        return committed

    # Iceberg gives incoming rows ids in ``iceberg_upsert_schema``; native
    # files get them here.
    df, schema_snapshot = rows_with_table_row_ids(
        table_keeps_row_ids(dt.columns, connector_config_id=dt.connector_config_id),
        df,
        schema_snapshot,
        already_written=staged is not None,
    )
    if staged is not None:
        require_staged_target(staged.parquet.datatable_id, dt)
        active_ids = frozenset(f.id for f in _active_data_files(session, datatable_id=dt.id))
        if active_ids != staged.active_file_ids:
            raise StagedWriteStale(
                f"DataTable {dt.id} active files changed since the upsert was staged"
            )
        delete_positions = staged.delete_positions
        transaction_id = staged.parquet.transaction_id
        data_key = staged.parquet.parquet_object_key
        delete_key = staged.delete_object_key
    else:
        try:
            with datatable_storage_scope(dt.tenant_id):
                delete_positions = _compute_delete_positions(
                    session,
                    datatable_id=dt.id,
                    incoming_keys=_incoming_key_set(df, effective_key),
                    key_columns=effective_key,
                    cancellation_check=cancellation_check,
                )
        except BlobUnavailableError:
            if not snapshot_on_missing_files:
                raise
            logger.warning(
                "datatable upsert falling back to snapshot because active files are missing: "
                "datatable=%s",
                datatable_id,
            )
            committed = commit_snapshot(
                session,
                datatable_id=datatable_id,
                df=df,
                schema_snapshot=schema_snapshot,
                idempotency_key=idempotency_key,
                committed_by=committed_by,
                message=message,
                downstream_policy=downstream_policy,
                materialization_context=materialization_context,
            )
            if cancellation_check is not None:
                cancellation_check()
            return committed

        transaction_id = uuid.uuid4()
        data_key = _build_transaction_key(dt.project_id, dt.id, transaction_id)
        if cancellation_check is not None:
            cancellation_check()
        try:
            with datatable_storage_scope(dt.tenant_id):
                write_parquet_blob(df, data_key)
        except ParquetIOError as exc:
            raise TransactionCommitError(str(exc)) from exc
        if cancellation_check is not None:
            cancellation_check()

        with datatable_storage_scope(dt.tenant_id):
            delete_key = _write_delete_file(
                project_id=dt.project_id,
                datatable_id=dt.id,
                transaction_id=transaction_id,
                delete_positions=delete_positions,
            )
    deleted_row_count = sum(len(v) for v in delete_positions.values())
    if cancellation_check is not None:
        cancellation_check()

    target_branch = _resolve_target_branch(session, dt=dt, committed_by=committed_by)
    parent_id = target_branch.head_transaction_id

    tx = DataTableTransaction(
        id=transaction_id,
        tenant_id=dt.tenant_id,
        datatable_id=dt.id,
        parent_transaction_id=parent_id,
        transaction_type=TRANSACTION_TYPE_UPSERT,
        parquet_object_key=data_key,
        row_count=len(df),
        committed_at=datetime.now(timezone.utc),
        committed_by=committed_by,
        schema_snapshot=schema_snapshot,
        idempotency_key=idempotency_key,
        message=message,
    )
    session.add(tx)
    session.flush()

    stats = _ensure_stats_row(session, datatable_id=dt.id, tenant_id=dt.tenant_id)
    file_order = stats.active_file_count
    _register_data_file(
        session,
        datatable=dt,
        transaction_id=tx.id,
        parquet_object_key=data_key,
        row_count=len(df),
        file_order=file_order,
        df=df,
    )
    new_active_files = stats.active_file_count + 1

    if delete_key is not None:
        delete_file = DataTableFile(
            tenant_id=dt.tenant_id,
            datatable_id=dt.id,
            content=CONTENT_DELETE,
            parquet_object_key=delete_key,
            row_count=deleted_row_count,
            size_bytes=0,
            begin_transaction_id=tx.id,
            end_transaction_id=None,
            file_order=file_order + 1,
            row_id_start=0,
            equality_ids=None,
            metadata_json={
                "deleted_files": {
                    str(fid): len(positions) for fid, positions in delete_positions.items()
                }
            },
        )
        session.add(delete_file)
        new_active_files += 1

    stats.record_count = _active_logical_row_count(session, datatable_id=dt.id)
    tx.effective_row_count = stats.record_count
    session.add(tx)
    stats.next_row_id = stats.next_row_id + len(df)
    stats.active_file_count = new_active_files
    session.add(stats)
    live_updated = _advance_branch_head(
        session,
        datatable=dt,
        branch=target_branch,
        transaction_id=tx.id,
        schema_snapshot=schema_snapshot,
        row_count=stats.record_count,
    )
    if live_updated:
        _publish_live_datatable_materialized(
            session,
            datatable=dt,
            transaction=tx,
            row_count=stats.record_count,
            columns_count=len(schema_snapshot),
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )

    logger.info(
        "datatable upsert committed: datatable=%s tx=%s parent=%s "
        "branch=%s data_key=%s delete_key=%s rows=%d deleted=%d active_files=%d",
        datatable_id,
        tx.id,
        parent_id,
        target_branch.name,
        data_key,
        delete_key or "(none)",
        len(df),
        deleted_row_count,
        new_active_files,
    )
    _maybe_enqueue_compaction(datatable_id=dt.id, stats=stats)
    return CommittedTransaction(
        transaction_id=tx.id,
        parquet_object_key=data_key,
        row_count=len(df),
    )


__all__ = [
    "_active_data_files",
    "_build_delete_file_key",
    "_compute_delete_positions",
    "_delete_positions_for_files",
    "commit_upsert",
]
