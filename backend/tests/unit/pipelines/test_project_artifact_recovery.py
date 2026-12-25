from __future__ import annotations

import hashlib
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest
from pyiceberg.schema import Schema
from pyiceberg.types import IntegerType, NestedField, StringType
from sqlmodel import Session, select

from backend.core.ops.project_artifact_recovery import (
    DataTableArtifactSpec,
    DataTableColumnSpec,
    FileArtifactSpec,
    ProjectArtifactRecoveryManifest,
    ProjectArtifactSpec,
    RecoveryConflictError,
    attach_table,
    ensure_file,
    ensure_project,
    validate_metadata_location,
)
from backend.core.security.sql_safety import is_valid_data_table_name
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.operations.project_artifact_recoveries import (
    STATUS_CANCELLED,
    STATUS_QUEUED,
    ProjectArtifactRecovery,
)
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile, DataTableStats
from backend.models.tables.transactions import DataTableTransaction


class _Snapshot:
    snapshot_id = 987654321
    timestamp_ms = 1_720_000_000_000
    summary = {"total-records": "42", "total-files-size": "8192"}


class _Table:
    def __init__(self, metadata_location: str) -> None:
        self.metadata_location = metadata_location

    def current_snapshot(self) -> _Snapshot:
        return _Snapshot()

    def schema(self) -> Schema:
        return Schema(
            NestedField(field_id=1, name="id", field_type=IntegerType()),
            NestedField(field_id=2, name="name", field_type=StringType()),
        )


class _Catalog:
    def __init__(self, table: _Table) -> None:
        self.table = table
        self.registered = False

    def create_namespace_if_not_exists(self, _namespace: str) -> None:
        return None

    def table_exists(self, _identifier: tuple[str, str]) -> bool:
        return self.registered

    def register_table(self, _identifier: tuple[str, str], metadata_location: str) -> _Table:
        assert metadata_location == self.table.metadata_location
        self.registered = True
        return self.table

    def load_table(self, _identifier: tuple[str, str]) -> _Table:
        return self.table


def _job(db_session: Session, admin_user: User, project_id: uuid.UUID) -> ProjectArtifactRecovery:
    row = ProjectArtifactRecovery(
        target_project_id=project_id,
        requested_by=admin_user.id,
        tenant_id=admin_user.tenant_id,
        manifest={},
    )
    db_session.add(row)
    db_session.flush()
    ensure_project(
        db_session,
        job=row,
        spec=ProjectArtifactSpec(id=project_id, name="Recovered project"),
    )
    return row


def test_manifest_requires_owner_for_tenant_scoped_project() -> None:
    with pytest.raises(ValueError, match="requires owner_id"):
        ProjectArtifactRecoveryManifest.model_validate(
            {
                "project": {
                    "id": str(uuid.uuid4()),
                    "tenant_id": str(uuid.uuid4()),
                    "name": "Recovered project",
                }
            }
        )


def _metadata_location(
    tmp_path: Path,
    project_id: uuid.UUID,
    table_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> str:
    namespace = f"p_{project_id.hex}"
    if tenant_id is not None:
        namespace = f"t_{tenant_id.hex}__{namespace}"
    path = tmp_path / "warehouse" / namespace / f"dt_{table_id.hex}" / "metadata"
    path.mkdir(parents=True)
    metadata = path / "00001-test.metadata.json"
    metadata.write_text("{}")
    return metadata.as_uri()


def test_attach_table_rebuilds_catalog_rows_without_copying(
    db_session: Session,
    admin_user: User,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    table_id = uuid.uuid4()
    job = _job(db_session, admin_user, project_id)
    location = _metadata_location(tmp_path, project_id, table_id, admin_user.tenant_id)
    monkeypatch.setattr(
        "backend.core.ops.project_artifact_recovery.warehouse_location",
        lambda _settings: (tmp_path / "warehouse").as_uri(),
    )
    catalog = _Catalog(_Table(location))
    spec = DataTableArtifactSpec(
        id=table_id,
        display_name="Recovered source",
        source_filename="source.csv",
        metadata_location=location,
    )

    assert attach_table(db_session, catalog=catalog, job=job, spec=spec) is True
    db_session.commit()
    assert attach_table(db_session, catalog=catalog, job=job, spec=spec) is False
    db_session.commit()

    table = db_session.get(DataTable, table_id)
    assert table is not None
    assert is_valid_data_table_name(table.pg_table_name)
    assert table.pg_table_name.startswith(
        f"data_{project_id.hex[:8]}_recovered_{table_id.hex[:8]}_"
    )
    assert table.row_count == 42
    assert table.columns == [{"name": "id", "type": "BIGINT"}, {"name": "name", "type": "TEXT"}]
    assert table.live_transaction_id is not None
    transaction = db_session.get(DataTableTransaction, table.live_transaction_id)
    assert transaction is not None
    assert transaction.iceberg_snapshot_id == _Snapshot.snapshot_id
    stats = db_session.get(DataTableStats, table_id)
    assert stats is not None
    assert stats.record_count == 42
    assert stats.total_size_bytes == 8192
    branches = db_session.exec(
        select(DataTableBranch).where(DataTableBranch.datatable_id == table_id)
    ).all()
    assert len(branches) == 1
    assert branches[0].head_transaction_id == transaction.id


def test_metadata_location_cannot_escape_target_table(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    table_id = uuid.uuid4()
    wrong_table_id = uuid.uuid4()
    location = _metadata_location(tmp_path, project_id, wrong_table_id, None)
    monkeypatch.setattr(
        "backend.core.ops.project_artifact_recovery.warehouse_location",
        lambda _settings: (tmp_path / "warehouse").as_uri(),
    )
    with pytest.raises(RecoveryConflictError, match="outside the target table"):
        validate_metadata_location(
            project_id=project_id,
            datatable_id=table_id,
            tenant_id=None,
            metadata_location=location,
        )


def test_metadata_location_accepts_same_table_from_sibling_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    table_id = uuid.uuid4()
    warehouse = tmp_path / "active" / "data" / "iceberg"
    monkeypatch.setattr(
        "backend.core.ops.project_artifact_recovery.warehouse_location",
        lambda _settings: warehouse.as_uri(),
    )
    namespace = f"t_{tenant_id.hex}__p_{project_id.hex}"
    metadata = (
        tmp_path
        / "surviving-runtime"
        / "data"
        / "iceberg"
        / namespace
        / f"dt_{table_id.hex}"
        / "metadata"
        / "00001-recovered.metadata.json"
    )
    metadata.parent.mkdir(parents=True)
    metadata.write_text("{}", encoding="utf-8")

    validate_metadata_location(
        project_id=project_id,
        datatable_id=table_id,
        tenant_id=tenant_id,
        metadata_location=metadata.as_uri(),
    )


class _NativeStorage:
    def __init__(self, key: str, size: int) -> None:
        self.key = key
        self.data = b"x" * size

    def exists(self, key: str) -> bool:
        return key == self.key

    def stored_size(self, key: str) -> int:
        assert key == self.key
        return len(self.data)

    def get(self, key: str) -> bytes:
        assert key == self.key
        return self.data


class _BlobStorage:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects

    def exists(self, key: str) -> bool:
        return key in self.objects

    def get(self, key: str) -> bytes:
        return self.objects[key]


def _file_spec(project_id: uuid.UUID, file_id: uuid.UUID, data: bytes) -> FileArtifactSpec:
    return FileArtifactSpec(
        id=file_id,
        name="Recovered source",
        filename="source.csv",
        size_bytes=len(data),
        blob_key=f"files/{project_id}/{file_id}.bin",
        content_hash=hashlib.sha256(data).hexdigest(),
    )


@pytest.mark.parametrize(
    ("stored_data", "error"),
    [
        (None, "does not exist"),
        (b"short", "size mismatch"),
        (b"changed!", "SHA-256 mismatch"),
    ],
)
def test_ensure_file_rejects_missing_or_tampered_blob_before_catalog_mutation(
    db_session: Session,
    admin_user: User,
    stored_data: bytes | None,
    error: str,
) -> None:
    project_id = uuid.uuid4()
    file_id = uuid.uuid4()
    expected = b"original"
    job = _job(db_session, admin_user, project_id)
    spec = _file_spec(project_id, file_id, expected)
    objects = {} if stored_data is None else {spec.blob_key: stored_data}

    with pytest.raises((FileNotFoundError, RecoveryConflictError), match=error):
        ensure_file(
            db_session,
            job=job,
            spec=spec,
            storage=_BlobStorage(objects),
        )

    assert db_session.get(FileAsset, file_id) is None


def test_ensure_file_verifies_blob_before_create_and_reuse(
    db_session: Session,
    admin_user: User,
) -> None:
    project_id = uuid.uuid4()
    file_id = uuid.uuid4()
    data = b"complete source bytes"
    job = _job(db_session, admin_user, project_id)
    spec = _file_spec(project_id, file_id, data)
    storage = _BlobStorage({spec.blob_key: data})

    assert ensure_file(db_session, job=job, spec=spec, storage=storage) is True
    db_session.commit()
    assert ensure_file(db_session, job=job, spec=spec, storage=storage) is False

    storage.objects[spec.blob_key] = b"x" * len(data)
    with pytest.raises(RecoveryConflictError, match="SHA-256 mismatch"):
        ensure_file(db_session, job=job, spec=spec, storage=storage)


def test_attach_native_table_rebuilds_verified_snapshot_head(
    db_session: Session,
    admin_user: User,
) -> None:
    from backend.core.ops.project_artifact_recovery_native import attach_native_table

    project_id = uuid.uuid4()
    table_id = uuid.uuid4()
    transaction_id = uuid.uuid4()
    key = f"datatables/{project_id}/{table_id}/transactions/{transaction_id}.parquet"
    job = _job(db_session, admin_user, project_id)
    spec = DataTableArtifactSpec(
        id=table_id,
        display_name="Recovered native source",
        storage_format="native",
        native_transaction_id=transaction_id,
        native_parquet_object_key=key,
        native_committed_at="2026-07-12T18:20:41-05:00",
        row_count=7547,
        size_bytes=1334090,
        columns=[
            DataTableColumnSpec(name="registry_id", type="TEXT"),
            DataTableColumnSpec(name="facility_name", type="TEXT"),
        ],
    )

    storage = _NativeStorage(key, 1334090)
    assert attach_native_table(db_session, job=job, spec=spec, storage=storage) is True
    db_session.commit()
    assert attach_native_table(db_session, job=job, spec=spec, storage=storage) is False
    db_session.commit()

    table = db_session.get(DataTable, table_id)
    assert table is not None
    assert is_valid_data_table_name(table.pg_table_name)
    assert table.pg_table_name.startswith(
        f"data_{project_id.hex[:8]}_recovered_{table_id.hex[:8]}_"
    )
    assert table.live_transaction_id == transaction_id
    assert table.row_count == 7547
    assert table.storage_format == "native"
    transaction = db_session.get(DataTableTransaction, transaction_id)
    assert transaction is not None
    assert transaction.parquet_object_key == key
    files = db_session.exec(
        select(DataTableFile).where(DataTableFile.datatable_id == table_id)
    ).all()
    assert len(files) == 1
    assert files[0].size_bytes == 1334090
    stats = db_session.get(DataTableStats, table_id)
    assert stats is not None
    assert stats.record_count == 7547
    assert stats.active_file_count == 1


def test_native_table_rejects_cross_table_object_key(
    db_session: Session,
    admin_user: User,
) -> None:
    from backend.core.ops.project_artifact_recovery_native import attach_native_table

    project_id = uuid.uuid4()
    table_id = uuid.uuid4()
    transaction_id = uuid.uuid4()
    wrong_key = f"datatables/{project_id}/{uuid.uuid4()}/transactions/{transaction_id}.parquet"
    job = _job(db_session, admin_user, project_id)
    spec = DataTableArtifactSpec(
        id=table_id,
        display_name="Wrong native source",
        storage_format="native",
        native_transaction_id=transaction_id,
        native_parquet_object_key=wrong_key,
        native_committed_at="2026-07-12T18:20:41-05:00",
        row_count=1,
        size_bytes=10,
        columns=[DataTableColumnSpec(name="id", type="TEXT")],
    )
    with pytest.raises(RecoveryConflictError, match="outside the target table"):
        attach_native_table(
            db_session,
            job=job,
            spec=spec,
            storage=_NativeStorage(wrong_key, 10),
        )


def test_cancelled_queued_recovery_cannot_start_when_worker_delivery_is_delayed(
    db_session: Session,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.workers.operations import project_artifact_recoveries as worker

    project_id = uuid.uuid4()
    manifest = ProjectArtifactRecoveryManifest(
        project=ProjectArtifactSpec(id=project_id, name="Must not be recovered")
    )
    job = ProjectArtifactRecovery(
        target_project_id=project_id,
        requested_by=admin_user.id,
        tenant_id=admin_user.tenant_id,
        manifest=manifest.model_dump(mode="json"),
        status=STATUS_QUEUED,
        cancel_requested=True,
    )
    db_session.add(job)
    db_session.commit()

    @contextmanager
    def test_session():
        yield db_session

    monkeypatch.setattr(worker.runtime, "get_session", test_session)

    worker._run(job.id)

    db_session.refresh(job)
    assert job.status == STATUS_CANCELLED
    assert db_session.get(Project, project_id) is None
