"""Rebuild project catalog rows from immutable artifacts that survived DB loss."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.project_artifact_recovery_manifest import (
    ConnectorArtifactSpec,
    DataTableArtifactSpec,
    DataTableColumnSpec,
    FileArtifactSpec,
    ProjectArtifactRecoveryManifest,
    ProjectArtifactSpec,
)
from backend.core.security.sql_safety import build_data_table_name
from backend.core.tables.iceberg.fileio import warehouse_location
from backend.core.tables.iceberg.identity import table_identifier
from backend.core.tables.transactions.common import _assert_datatable_write_scope
from backend.models.connectors.configs import ConnectorConfig
from backend.models.file_asset import FileAsset
from backend.models.operations.project_artifact_recoveries import ProjectArtifactRecovery
from backend.models.projects.projects import Project
from backend.models.tables.branches import DEFAULT_BRANCH_NAME, DataTableBranch
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)
from backend.models.tables.files import DataTableStats
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_SNAPSHOT,
    DataTableTransaction,
)
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage


class Catalog(Protocol):
    def create_namespace_if_not_exists(self, namespace: str) -> None: ...

    def table_exists(self, identifier: tuple[str, str]) -> bool: ...

    def register_table(self, identifier: tuple[str, str], metadata_location: str) -> Any: ...

    def load_table(self, identifier: tuple[str, str]) -> Any: ...


class RecoveryConflictError(RuntimeError):
    """A requested ID is already owned by a different catalog object."""


def _verify_object_bytes(
    *,
    storage: ObjectStorageBackend,
    object_key: str,
    expected_size: int,
    expected_sha256: str | None,
    artifact_label: str,
) -> None:
    if not storage.exists(object_key):
        raise FileNotFoundError(f"{artifact_label} does not exist: {object_key}")
    try:
        data = storage.get(object_key)
    except ObjectNotFoundError as exc:
        raise FileNotFoundError(f"{artifact_label} does not exist: {object_key}") from exc
    actual_size = len(data)
    if actual_size != expected_size:
        raise RecoveryConflictError(
            f"{artifact_label} size mismatch: expected {expected_size}, got {actual_size}"
        )
    if expected_sha256 is None:
        return
    actual_sha256 = hashlib.sha256(data).hexdigest()
    if actual_sha256 != expected_sha256.lower():
        raise RecoveryConflictError(
            f"{artifact_label} SHA-256 mismatch: expected {expected_sha256.lower()}, "
            f"got {actual_sha256}"
        )


def _set_original_timestamps(
    row: Any,
    created_at: datetime | None,
    updated_at: datetime | None,
) -> None:
    if created_at is not None:
        row.created_at = created_at
    if updated_at is not None:
        row.updated_at = updated_at


def ensure_project(
    session: Session,
    *,
    job: ProjectArtifactRecovery,
    spec: ProjectArtifactSpec,
) -> tuple[Project, bool]:
    if spec.id != job.target_project_id:
        raise RecoveryConflictError("manifest project id does not match recovery target")
    if spec.tenant_id != job.tenant_id:
        raise RecoveryConflictError("manifest tenant id does not match recovery target")
    owner_id = spec.owner_id or job.requested_by
    existing = session.get(Project, spec.id)
    if existing is not None:
        if existing.tenant_id != job.tenant_id or existing.owner_id != owner_id:
            raise RecoveryConflictError(
                "target project id already belongs to another owner or tenant"
            )
        return existing, False
    row = Project(
        id=spec.id,
        tenant_id=job.tenant_id,
        owner_id=owner_id,
        name=spec.name,
        description=spec.description,
    )
    _set_original_timestamps(row, spec.created_at, spec.updated_at)
    session.add(row)
    session.flush()
    return row, True


def ensure_connector(
    session: Session,
    *,
    job: ProjectArtifactRecovery,
    spec: ConnectorArtifactSpec,
) -> bool:
    existing = session.get(ConnectorConfig, spec.id)
    if existing is not None:
        if existing.project_id != job.target_project_id or existing.tenant_id != job.tenant_id:
            raise RecoveryConflictError(f"connector id {spec.id} is outside the recovery project")
        return False
    row = ConnectorConfig(
        id=spec.id,
        tenant_id=job.tenant_id,
        project_id=job.target_project_id,
        connector_type=spec.connector_type,
        display_name=spec.display_name,
        credentials_encrypted="",
        config_json=spec.config_json,
        status="disconnected",
    )
    _set_original_timestamps(row, spec.created_at, spec.updated_at)
    session.add(row)
    session.flush()
    return True


def ensure_file(
    session: Session,
    *,
    job: ProjectArtifactRecovery,
    spec: FileArtifactSpec,
    storage: ObjectStorageBackend | None = None,
) -> bool:
    with tenant_scope(job.tenant_id):
        _verify_object_bytes(
            storage=storage or get_object_storage(),
            object_key=spec.blob_key,
            expected_size=spec.size_bytes,
            expected_sha256=spec.content_hash,
            artifact_label=f"source blob for file {spec.id}",
        )
    existing = session.get(FileAsset, spec.id)
    if existing is not None:
        if existing.project_id != job.target_project_id or existing.tenant_id != job.tenant_id:
            raise RecoveryConflictError(f"file id {spec.id} is outside the recovery project")
        if existing.blob_key != spec.blob_key:
            raise RecoveryConflictError(f"file id {spec.id} points at a different blob")
        if existing.size_bytes != spec.size_bytes or existing.content_hash != spec.content_hash:
            raise RecoveryConflictError(f"file id {spec.id} has different integrity metadata")
        return False
    row = FileAsset(
        id=spec.id,
        tenant_id=job.tenant_id,
        project_id=job.target_project_id,
        created_by=job.requested_by,
        name=spec.name,
        filename=spec.filename,
        content_type=spec.content_type,
        size_bytes=spec.size_bytes,
        blob_key=spec.blob_key,
        content_hash=spec.content_hash,
        extra_metadata=spec.metadata,
    )
    _set_original_timestamps(row, spec.created_at, spec.updated_at)
    session.add(row)
    session.flush()
    return True


def validate_metadata_location(
    *,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    metadata_location: str,
) -> None:
    namespace, name = table_identifier(project_id, datatable_id, tenant_id=tenant_id)
    expected = f"{warehouse_location(settings).rstrip('/')}/{namespace}/{name}/metadata/"
    expected_uri = urlsplit(expected)
    actual_uri = urlsplit(metadata_location)
    if (actual_uri.scheme, actual_uri.netloc) != (expected_uri.scheme, expected_uri.netloc):
        raise RecoveryConflictError("Iceberg metadata location uses the wrong storage backend")
    if actual_uri.scheme == "file":
        expected_path = Path(unquote(expected_uri.path)).resolve()
        actual_path = Path(unquote(actual_uri.path)).resolve()
        if not actual_path.is_relative_to(expected_path):
            warehouse_path = expected_path.parents[2]
            if warehouse_path.name != "iceberg" or warehouse_path.parent.name != "data":
                raise RecoveryConflictError("Iceberg metadata location is outside the target table")
            runtime_group = warehouse_path.parent.parent.parent
            try:
                relative = actual_path.relative_to(runtime_group)
            except ValueError as exc:
                raise RecoveryConflictError(
                    "Iceberg metadata location is outside Lodge storage roots"
                ) from exc
            expected_tail = (
                "data",
                "iceberg",
                namespace,
                name,
                "metadata",
                actual_path.name,
            )
            if len(relative.parts) != 7 or relative.parts[1:] != expected_tail:
                raise RecoveryConflictError("Iceberg metadata location is outside the target table")
        if not actual_path.is_file():
            raise FileNotFoundError(f"Iceberg metadata file does not exist: {actual_path}")
    elif not metadata_location.startswith(expected):
        raise RecoveryConflictError("Iceberg metadata location is outside the target table")


def _lodge_type(field_type: Any) -> str:
    from pyiceberg.types import (
        BooleanType,
        DateType,
        DecimalType,
        DoubleType,
        FloatType,
        IntegerType,
        LongType,
        TimestampType,
        TimestamptzType,
        TimeType,
    )

    if isinstance(field_type, (IntegerType, LongType)):
        return "BIGINT"
    if isinstance(field_type, (FloatType, DoubleType, DecimalType)):
        return "DOUBLE PRECISION"
    if isinstance(field_type, BooleanType):
        return "BOOLEAN"
    if isinstance(field_type, (DateType, TimeType, TimestampType, TimestamptzType)):
        return "TIMESTAMP"
    return "TEXT"


def attach_table(
    session: Session,
    *,
    catalog: Catalog,
    job: ProjectArtifactRecovery,
    spec: DataTableArtifactSpec,
) -> bool:
    if spec.storage_format == STORAGE_FORMAT_NATIVE:
        from backend.core.ops.project_artifact_recovery_native import attach_native_table

        return attach_native_table(session, job=job, spec=spec)
    assert spec.metadata_location is not None
    validate_metadata_location(
        project_id=job.target_project_id,
        datatable_id=spec.id,
        tenant_id=job.tenant_id,
        metadata_location=spec.metadata_location,
    )
    identifier = table_identifier(job.target_project_id, spec.id, tenant_id=job.tenant_id)
    catalog.create_namespace_if_not_exists(identifier[0])
    if not catalog.table_exists(identifier):
        table = catalog.register_table(identifier, spec.metadata_location)
    else:
        table = catalog.load_table(identifier)
        if table.metadata_location != spec.metadata_location:
            raise RecoveryConflictError(f"catalog table {spec.id} points at different metadata")

    snapshot = table.current_snapshot()
    if snapshot is None:
        raise RecoveryConflictError(f"Iceberg table {spec.id} has no committed snapshot")
    summary = snapshot.summary or {}
    row_count = int(summary.get("total-records") or 0)
    size_bytes = int(summary.get("total-files-size") or 0)
    columns = [
        {"name": field.name, "type": _lodge_type(field.field_type)}
        for field in table.schema().fields
    ]
    committed_at = datetime.fromtimestamp(snapshot.timestamp_ms / 1000, tz=timezone.utc)
    transaction_id = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"lodge:iceberg-recovery:{job.target_project_id}:{spec.id}:{snapshot.snapshot_id}",
    )
    object_ref = f"iceberg://{identifier[0]}/{identifier[1]}"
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
            storage_format=STORAGE_FORMAT_ICEBERG,
        )
        _set_original_timestamps(datatable, spec.created_at, spec.updated_at)
        session.add(datatable)
        session.flush()
    elif datatable.project_id != job.target_project_id or datatable.tenant_id != job.tenant_id:
        raise RecoveryConflictError(f"datatable id {spec.id} is outside the recovery project")
    elif datatable.storage_format != STORAGE_FORMAT_ICEBERG:
        raise RecoveryConflictError(f"datatable id {spec.id} is not an Iceberg table")
    _assert_datatable_write_scope(datatable)

    transaction = session.get(DataTableTransaction, transaction_id)
    if transaction is None:
        transaction = DataTableTransaction(
            id=transaction_id,
            tenant_id=job.tenant_id,
            datatable_id=spec.id,
            transaction_type=TRANSACTION_TYPE_SNAPSHOT,
            parquet_object_key=object_ref,
            row_count=row_count,
            committed_at=committed_at,
            committed_by=job.requested_by,
            schema_snapshot=columns,
            idempotency_key=f"recovery:{snapshot.snapshot_id}",
            message="Recovered from surviving Iceberg metadata",
            iceberg_snapshot_id=snapshot.snapshot_id,
        )
        session.add(transaction)
        session.flush()

    branch = session.get(DataTableBranch, uuid.uuid5(uuid.NAMESPACE_URL, f"{spec.id}:main"))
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
        session.add(branch)
    else:
        branch.head_transaction_id = transaction_id
        session.add(branch)

    stats = session.get(DataTableStats, spec.id)
    if stats is None:
        stats = DataTableStats(datatable_id=spec.id, tenant_id=job.tenant_id)
    stats.record_count = row_count
    stats.next_row_id = row_count
    stats.total_size_bytes = size_bytes
    stats.active_file_count = 0
    session.add(stats)

    datatable.display_name = spec.display_name
    datatable.pg_table_name = pg_table_name
    datatable.columns = columns
    datatable.row_count = row_count
    datatable.live_transaction_id = transaction_id
    session.add(datatable)
    session.flush()
    return created


__all__ = [
    "DataTableColumnSpec",
    "DataTableArtifactSpec",
    "FileArtifactSpec",
    "ProjectArtifactRecoveryManifest",
    "RecoveryConflictError",
    "attach_table",
    "ensure_connector",
    "ensure_file",
    "ensure_project",
    "validate_metadata_location",
]
