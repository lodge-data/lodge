"""Reattach native Parquet table heads without copying surviving row data."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.project_artifact_recovery import (
    DataTableArtifactSpec,
    RecoveryConflictError,
    _set_original_timestamps,
    _verify_object_bytes,
)
from backend.core.security.sql_safety import build_data_table_name
from backend.core.tables.transactions.common import _assert_datatable_write_scope
from backend.models.operations.project_artifact_recoveries import ProjectArtifactRecovery
from backend.models.tables.branches import DEFAULT_BRANCH_NAME, DataTableBranch
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile, DataTableStats
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_SNAPSHOT,
    DataTableTransaction,
)
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage


def _validate_native_object(
    *,
    project_id: uuid.UUID,
    spec: DataTableArtifactSpec,
    storage: ObjectStorageBackend,
) -> tuple[str, uuid.UUID, int, int, list[dict[str, str]]]:
    transaction_id = spec.native_transaction_id
    object_key = spec.native_parquet_object_key
    row_count = spec.row_count
    size_bytes = spec.size_bytes
    columns = spec.columns
    assert transaction_id is not None
    assert object_key is not None
    assert row_count is not None
    assert size_bytes is not None
    assert columns is not None
    expected_key = f"datatables/{project_id}/{spec.id}/transactions/{transaction_id}.parquet"
    if object_key != expected_key:
        raise RecoveryConflictError("native Parquet key is outside the target table")
    _verify_object_bytes(
        storage=storage,
        object_key=object_key,
        expected_size=size_bytes,
        expected_sha256=None,
        artifact_label=f"native Parquet object for table {spec.id}",
    )
    return (
        object_key,
        transaction_id,
        row_count,
        size_bytes,
        [column.model_dump() for column in columns],
    )


def _default_branch(session: Session, datatable_id: uuid.UUID) -> DataTableBranch | None:
    return session.scalars(
        select(DataTableBranch).where(
            DataTableBranch.datatable_id == datatable_id,
            col(DataTableBranch.is_default).is_(True),
        )
    ).first()


def attach_native_table(
    session: Session,
    *,
    job: ProjectArtifactRecovery,
    spec: DataTableArtifactSpec,
    storage: ObjectStorageBackend | None = None,
) -> bool:
    """Restore a native table at one verified, complete snapshot head."""
    with tenant_scope(job.tenant_id):
        object_key, transaction_id, row_count, size_bytes, columns = _validate_native_object(
            project_id=job.target_project_id,
            spec=spec,
            storage=storage or get_object_storage(),
        )
    pg_table_name = build_data_table_name(
        job.target_project_id,
        f"recovered_{spec.id.hex[:8]}_{spec.display_name}",
    )
    datatable = session.get(DataTable, spec.id)
    created = datatable is None
    if datatable is None:
        datatable = DataTable(
            id=spec.id,
            tenant_id=job.tenant_id,
            project_id=job.target_project_id,
            display_name=spec.display_name,
            pg_table_name=pg_table_name,
            columns=columns,
            row_count=row_count,
            source_filename=spec.source_filename,
            source_path=spec.source_path,
            connector_config_id=spec.connector_config_id,
            content_hash=spec.content_hash,
            storage_format=STORAGE_FORMAT_NATIVE,
        )
        _set_original_timestamps(datatable, spec.created_at, spec.updated_at)
        session.add(datatable)
        session.flush()
    elif datatable.project_id != job.target_project_id or datatable.tenant_id != job.tenant_id:
        raise RecoveryConflictError(f"datatable id {spec.id} is outside the recovery project")
    elif datatable.storage_format != STORAGE_FORMAT_NATIVE:
        raise RecoveryConflictError(f"datatable id {spec.id} is not a native table")
    _assert_datatable_write_scope(datatable)

    transaction = session.get(DataTableTransaction, transaction_id)
    if transaction is None:
        assert spec.native_committed_at is not None
        transaction = DataTableTransaction(
            id=transaction_id,
            tenant_id=job.tenant_id,
            datatable_id=spec.id,
            transaction_type=TRANSACTION_TYPE_SNAPSHOT,
            parquet_object_key=object_key,
            row_count=row_count,
            committed_at=spec.native_committed_at,
            committed_by=job.requested_by,
            schema_snapshot=columns,
            idempotency_key=f"recovery:{transaction_id}",
            message="Recovered from surviving native Parquet snapshot",
        )
        session.add(transaction)
        session.flush()
    elif transaction.datatable_id != spec.id or transaction.parquet_object_key != object_key:
        raise RecoveryConflictError(
            f"native transaction id {transaction_id} points at a different artifact"
        )

    file_id = uuid.uuid5(uuid.NAMESPACE_URL, f"lodge:native-recovery:{spec.id}:{transaction_id}")
    data_file = session.get(DataTableFile, file_id)
    if data_file is None:
        data_file = DataTableFile(
            id=file_id,
            tenant_id=job.tenant_id,
            datatable_id=spec.id,
            content=CONTENT_DATA,
            parquet_object_key=object_key,
            row_count=row_count,
            size_bytes=size_bytes,
            begin_transaction_id=transaction_id,
            file_order=0,
            row_id_start=0,
            metadata_json={"recovered": True},
        )
        session.add(data_file)
    elif data_file.parquet_object_key != object_key:
        raise RecoveryConflictError(f"native data file id {file_id} points at another object")

    branch = _default_branch(session, spec.id)
    if branch is None:
        branch = DataTableBranch(
            id=uuid.uuid5(uuid.NAMESPACE_URL, f"{spec.id}:main"),
            tenant_id=job.tenant_id,
            datatable_id=spec.id,
            name=DEFAULT_BRANCH_NAME,
            head_transaction_id=transaction_id,
            is_default=True,
            created_by=job.requested_by,
        )
    else:
        branch.head_transaction_id = transaction_id
    session.add(branch)

    stats = session.get(DataTableStats, spec.id)
    if stats is None:
        stats = DataTableStats(datatable_id=spec.id, tenant_id=job.tenant_id)
    stats.record_count = row_count
    stats.next_row_id = row_count
    stats.total_size_bytes = size_bytes
    stats.active_file_count = 1
    session.add(stats)

    datatable.display_name = spec.display_name
    datatable.pg_table_name = pg_table_name
    datatable.columns = columns
    datatable.row_count = row_count
    datatable.live_transaction_id = transaction_id
    session.add(datatable)
    session.flush()
    return created


__all__ = ["attach_native_table"]
