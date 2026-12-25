"""Snapshot and append commit operations for DataTable transactions."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import pandas as pd
from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.access.files import declare_access_column
from backend.core.tables.ingestion.column_schema import (
    rows_with_table_row_ids,
    table_keeps_row_ids,
)
from backend.core.tables.storage.parquet import ParquetIOError, write_parquet_blob
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.common import (
    _acquire_datatable_write_lock,
    _active_logical_row_count,
    _advance_branch_head,
    _assert_datatable_write_scope,
    _branch_owned_datatable_for_write,
    _build_transaction_key,
    _close_active_files,
    _ensure_stats_row,
    _find_existing_transaction,
    _publish_live_datatable_materialized,
    _refresh_stats_after_snapshot,
    _register_data_file,
    _resolve_target_branch,
    _to_committed_transaction,
)
from backend.core.tables.transactions.compaction import _maybe_enqueue_compaction
from backend.core.tables.transactions.fingerprint import snapshot_fingerprint
from backend.core.tables.transactions.staging import StagedParquet, require_staged_target
from backend.core.tables.transactions.types import CommittedTransaction, TransactionCommitError
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_APPEND,
    TRANSACTION_TYPE_SNAPSHOT,
    DataTableTransaction,
)

logger = logging.getLogger(__name__)


def _data_parquet(
    *,
    dt: DataTable,
    df: pd.DataFrame,
    staged: StagedParquet | None,
) -> tuple[uuid.UUID, str]:
    """Return the transaction id and parquet key, writing the blob unless staged."""
    if staged is not None:
        require_staged_target(staged.datatable_id, dt)
        return staged.transaction_id, staged.parquet_object_key
    transaction_id = uuid.uuid4()
    parquet_key = _build_transaction_key(dt.project_id, dt.id, transaction_id)
    try:
        with datatable_storage_scope(dt.tenant_id):
            write_parquet_blob(df, parquet_key)
    except ParquetIOError as exc:
        raise TransactionCommitError(str(exc)) from exc
    return transaction_id, parquet_key


def commit_snapshot(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    df: pd.DataFrame,
    schema_snapshot: list[dict],
    idempotency_key: str,
    committed_by: Optional[uuid.UUID] = None,
    message: Optional[str] = None,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    staged: StagedParquet | None = None,
    skip_unchanged: bool = False,
) -> CommittedTransaction:
    """Commit a snapshot transaction for the given DataTable.

    ``staged`` names a parquet already written before this transaction opened
    (see ``staging``), so the commit does no object-storage I/O.

    ``skip_unchanged`` is for writers that rewrite a table wholesale on a
    cadence (connector syncs, transforms, pipeline functions): rows identical to the branch head
    keep the head and come back ``unchanged`` instead of committing. Writers
    that must leave a new revision behind (restores, merges, recoveries,
    agent deliveries) leave it off.
    """
    dt = visible_scoped_row_or_none(session, DataTable, datatable_id)
    if dt is None:
        raise TransactionCommitError(f"DataTable {datatable_id} not found.")
    dt = _branch_owned_datatable_for_write(session, dt, action="commit rows to it")
    _assert_datatable_write_scope(dt)
    schema_snapshot = declare_access_column(schema_snapshot, df)
    _acquire_datatable_write_lock(session, dt.id)

    # Dedup against the table actually being written. Inside a branch that is
    # the working copy, whose transaction ledger starts empty, so a key already
    # spent on Main does not suppress the branch's own commit.
    existing = _find_existing_transaction(
        session,
        datatable_id=dt.id,
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        logger.info(
            "commit_snapshot dedup hit: datatable=%s idempotency_key=%s -> tx=%s",
            datatable_id,
            idempotency_key,
            existing.id,
        )
        return _to_committed_transaction(existing)

    # Rows identical to the branch head are not a new version of the table: keep
    # the head, so its live transaction (and every mapping's freshness) holds.
    fingerprint: str | None = None
    target_branch = None
    if skip_unchanged:
        fingerprint = snapshot_fingerprint(df, schema_snapshot)
        target_branch = _resolve_target_branch(session, dt=dt, committed_by=committed_by)
        head = (
            session.get(DataTableTransaction, target_branch.head_transaction_id)
            if target_branch.head_transaction_id is not None
            else None
        )
        if head is not None and head.content_fingerprint == fingerprint:
            logger.info(
                "commit_snapshot unchanged: datatable=%s head=%s rows=%d",
                datatable_id,
                head.id,
                len(df),
            )
            return _to_committed_transaction(head)._replace(unchanged=True)

    if dt.storage_format == STORAGE_FORMAT_ICEBERG:
        from backend.core.tables.transactions.iceberg_commits import commit_iceberg

        return commit_iceberg(
            session,
            dt=dt,
            df=df,
            transaction_type=TRANSACTION_TYPE_SNAPSHOT,
            schema_snapshot=schema_snapshot,
            idempotency_key=idempotency_key,
            committed_by=committed_by,
            message=message,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
            content_fingerprint=fingerprint,
            target_branch=target_branch,
        )

    transaction_id, parquet_key = _data_parquet(dt=dt, df=df, staged=staged)

    if target_branch is None:
        target_branch = _resolve_target_branch(session, dt=dt, committed_by=committed_by)
    parent_id = target_branch.head_transaction_id

    tx = DataTableTransaction(
        id=transaction_id,
        tenant_id=dt.tenant_id,
        datatable_id=dt.id,
        parent_transaction_id=parent_id,
        transaction_type=TRANSACTION_TYPE_SNAPSHOT,
        parquet_object_key=parquet_key,
        row_count=len(df),
        effective_row_count=len(df),
        committed_at=datetime.now(timezone.utc),
        committed_by=committed_by,
        schema_snapshot=schema_snapshot,
        idempotency_key=idempotency_key,
        message=message,
        content_fingerprint=fingerprint,
    )
    session.add(tx)
    session.flush()

    from backend.modules.modeling.output_access import protect_model_table_snapshot

    protect_model_table_snapshot(session, dt, tx, materialization_context)

    live_updated = _advance_branch_head(
        session,
        datatable=dt,
        branch=target_branch,
        transaction_id=tx.id,
        schema_snapshot=schema_snapshot,
        row_count=len(df),
    )

    _close_active_files(session, datatable_id=dt.id, end_transaction_id=tx.id)
    _register_data_file(
        session,
        datatable=dt,
        transaction_id=tx.id,
        parquet_object_key=parquet_key,
        row_count=len(df),
        df=df,
    )
    _refresh_stats_after_snapshot(
        session,
        datatable_id=dt.id,
        new_record_count=len(df),
    )
    if live_updated:
        _publish_live_datatable_materialized(
            session,
            datatable=dt,
            transaction=tx,
            row_count=len(df),
            columns_count=len(schema_snapshot),
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )

    logger.info(
        "datatable transaction committed: datatable=%s tx=%s parent=%s branch=%s key=%s rows=%d",
        datatable_id,
        tx.id,
        parent_id,
        target_branch.name,
        parquet_key,
        len(df),
    )
    return CommittedTransaction(
        transaction_id=tx.id,
        parquet_object_key=parquet_key,
        row_count=len(df),
    )


def commit_append(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    df: pd.DataFrame,
    schema_snapshot: list[dict],
    idempotency_key: str,
    committed_by: Optional[uuid.UUID] = None,
    message: Optional[str] = None,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    enqueue_compaction: bool = True,
    staged: StagedParquet | None = None,
    reconcile_inferred_types: bool = False,
    schema_actor_id: uuid.UUID | None = None,
) -> CommittedTransaction:
    """Commit an append transaction holding only the new rows.

    ``staged`` names a parquet already written before this transaction opened
    (see ``staging``), so the commit does no object-storage I/O.
    """
    dt = visible_scoped_row_or_none(session, DataTable, datatable_id)
    if dt is None:
        raise TransactionCommitError(f"DataTable {datatable_id} not found.")
    dt = _branch_owned_datatable_for_write(session, dt, action="commit rows to it")
    _assert_datatable_write_scope(dt)
    df, schema_snapshot = rows_with_table_row_ids(
        table_keeps_row_ids(dt.columns, connector_config_id=dt.connector_config_id),
        df,
        schema_snapshot,
        already_written=staged is not None,
    )
    schema_snapshot = declare_access_column(schema_snapshot, df)
    _acquire_datatable_write_lock(session, dt.id)

    # Dedup against the table actually being written. Inside a branch that is
    # the working copy, whose transaction ledger starts empty, so a key already
    # spent on Main does not suppress the branch's own commit.
    existing = _find_existing_transaction(
        session,
        datatable_id=dt.id,
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        logger.info(
            "commit_append dedup hit: datatable=%s idempotency_key=%s -> tx=%s",
            datatable_id,
            idempotency_key,
            existing.id,
        )
        return _to_committed_transaction(existing)

    original_columns = list(dt.columns or [])
    if reconcile_inferred_types:
        from backend.core.tables.transactions.schema_reconcile import (
            reconcile_text_columns,
            text_candidates_for_frame,
        )

        # The lock serializes competing appenders; refresh before deriving a
        # schema so an earlier appender's correction cannot be overwritten.
        session.refresh(dt)
        original_columns = list(dt.columns or [])
        candidates = text_candidates_for_frame(dt, df)
        from backend.core.tables.access.governor import CompleteCopyRefused

        try:
            if candidates and schema_actor_id is not None:
                from backend.core.auth.project_access import verify_project_access
                from backend.core.middleware.principal_context import (
                    AccessPrincipal,
                    principal_scope,
                )
                from backend.models.access.users import User
                from backend.workers.access_context import require_system_access

                require_system_access()
                actor = session.get(User, schema_actor_id)
                if actor is None or not actor.is_active:
                    raise ValueError("The upload's initiating user is no longer active.")
                with principal_scope(AccessPrincipal("user", str(schema_actor_id))):
                    from fastapi import HTTPException

                    try:
                        verify_project_access(
                            session, dt.project_id, actor, capability="asset.write.content"
                        )
                    except HTTPException as exc:
                        raise ValueError(
                            "The upload's initiating user no longer has permission to write."
                        ) from exc
                    corrected = reconcile_text_columns(session, dt, candidates, incoming_text=True)
            else:
                corrected = reconcile_text_columns(session, dt, candidates, incoming_text=True)
        except CompleteCopyRefused as exc:
            raise ValueError(
                "Reconciling a column type requires access to all table rows and columns."
            ) from exc
        schema_snapshot = declare_access_column(corrected, df)

    if dt.storage_format == STORAGE_FORMAT_ICEBERG:
        from backend.core.tables.transactions.iceberg_commits import commit_iceberg

        return commit_iceberg(
            session,
            dt=dt,
            df=df,
            transaction_type=TRANSACTION_TYPE_APPEND,
            schema_snapshot=schema_snapshot,
            idempotency_key=idempotency_key,
            committed_by=committed_by,
            message=message,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )

    transaction_id, parquet_key = _data_parquet(dt=dt, df=df, staged=staged)

    target_branch = _resolve_target_branch(session, dt=dt, committed_by=committed_by)
    parent_id = target_branch.head_transaction_id

    tx = DataTableTransaction(
        id=transaction_id,
        tenant_id=dt.tenant_id,
        datatable_id=dt.id,
        parent_transaction_id=parent_id,
        transaction_type=TRANSACTION_TYPE_APPEND,
        parquet_object_key=parquet_key,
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
        parquet_object_key=parquet_key,
        row_count=len(df),
        file_order=file_order,
        df=df,
    )
    stats.record_count = _active_logical_row_count(session, datatable_id=dt.id)
    tx.effective_row_count = stats.record_count
    session.add(tx)
    stats.next_row_id = stats.next_row_id + len(df)
    stats.active_file_count = stats.active_file_count + 1
    session.add(stats)
    live_updated = _advance_branch_head(
        session,
        datatable=dt,
        branch=target_branch,
        transaction_id=tx.id,
        schema_snapshot=schema_snapshot,
        row_count=stats.record_count,
    )
    if live_updated and reconcile_inferred_types and original_columns != schema_snapshot:
        from backend.core.tables.transactions.schema_reconcile import record_reconciled_schema

        record_reconciled_schema(session, dt, schema_snapshot)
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
        "datatable append committed: datatable=%s tx=%s parent=%s "
        "branch=%s key=%s rows=%d active_files=%d",
        datatable_id,
        tx.id,
        parent_id,
        target_branch.name,
        parquet_key,
        len(df),
        stats.active_file_count,
    )
    if enqueue_compaction:
        _maybe_enqueue_compaction(datatable_id=dt.id, stats=stats)
    return CommittedTransaction(
        transaction_id=tx.id,
        parquet_object_key=parquet_key,
        row_count=len(df),
    )


__all__ = [
    "commit_append",
    "commit_snapshot",
]
