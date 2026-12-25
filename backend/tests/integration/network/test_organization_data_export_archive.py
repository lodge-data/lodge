"""The organization export worker writes a complete archive and nothing secret.

Runs the real archive builder and publish step against the database as the
worker sees it (the system role, every row, no request scope) and a local
object store, then opens the published ZIP the way a customer would.
"""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

import backend.core.runtime.sessions as runtime_sessions
import backend.modules.object_storage as object_storage_package
from backend.config import settings
from backend.core.auth.local import hash_password
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.runtime import Refused
from backend.models.access.users import User
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.models.tenants.data_exports import TenantDataExport
from backend.modules.compliance.dlp import DlpBlockedError
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.tenants import data_export_archive
from backend.modules.tenants.data_export_runs import (
    REQUESTER_NOT_ADMINISTRATOR,
    claim_data_export,
    enqueue_data_export,
    is_downloadable,
)
from backend.modules.tenants.service import create_tenant
from backend.workers import runtime as worker_runtime
from backend.workers import tenant_data_exports as export_worker

pytestmark = pytest.mark.integration

WEBHOOK_SECRET = "whsec-never-exported-" + uuid.uuid4().hex
PASSWORD = "correct horse battery staple"


@pytest.fixture
def storage(tmp_path, monkeypatch) -> LocalFilesystemBackend:
    backend = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr(data_export_archive, "get_object_storage", lambda: backend)
    monkeypatch.setattr(object_storage_package, "get_object_storage", lambda: backend)
    return backend


@pytest.fixture
def worker_sessions(owner_engine, monkeypatch) -> None:
    """The worker's pools, pointed at the system role like production."""

    monkeypatch.setattr(worker_runtime, "get_session", lambda: Session(owner_engine))

    @contextmanager
    def progress_session() -> Iterator[Session]:
        with Session(owner_engine) as session:
            yield session

    monkeypatch.setattr(runtime_sessions, "progress_session", progress_session)


def _organization(session: Session, label: str, storage: LocalFilesystemBackend) -> SimpleNamespace:
    suffix = uuid.uuid4().hex[:8]
    tenant = create_tenant(session, name=f"{label} {suffix}", slug=f"{label.lower()}-{suffix}")
    admin = User(
        id=uuid.uuid4(),
        email=f"{label.lower()}-{suffix}@example.test",
        display_name=f"{label} admin",
        hashed_password=hash_password(PASSWORD),
        is_admin=True,
        is_active=True,
        tenant_id=tenant.id,
    )
    session.add(admin)
    session.flush()
    project = Project(name=f"{label} project", owner_id=admin.id, tenant_id=tenant.id)
    session.add(project)
    session.flush()
    stored = FileAsset(
        project_id=project.id,
        tenant_id=tenant.id,
        name=f"{label} quarterly results",
        filename="results.bin",
        blob_key=f"originals/{suffix}/results.bin",
        size_bytes=0,
    )
    missing = FileAsset(
        project_id=project.id,
        tenant_id=tenant.id,
        name=f"{label} lost upload",
        filename="lost.csv",
        blob_key=f"originals/{suffix}/lost.csv",
        size_bytes=0,
    )
    webhook = WebhookSubscription(
        tenant_id=tenant.id,
        user_id=admin.id,
        name=f"{label} hook",
        url="https://hooks.example.test/receive",
        secret=WEBHOOK_SECRET,
        event_patterns=["*"],
    )
    session.add_all([stored, missing, webhook])
    session.commit()
    payload = (label.encode() + bytes(range(256))) * 4096
    with tenant_scope(tenant.id):
        storage.put(stored.blob_key, payload)
    return SimpleNamespace(
        tenant=tenant.id,
        admin=admin.id,
        email=admin.email,
        project=project.id,
        stored=stored.id,
        missing=missing.id,
        payload=payload,
    )


def _claimed_run(owner_engine, org: SimpleNamespace) -> tuple[uuid.UUID, uuid.UUID]:
    with Session(owner_engine) as session:
        run, created = enqueue_data_export(session, tenant_id=org.tenant, actor_id=org.admin)
        assert created
        session.commit()
        claim = claim_data_export(session, run_id=run.id)
        assert not isinstance(claim, Refused)
        session.commit()
        return run.id, claim.lease_token


def _lease(order: list[str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        check=lambda: None,
        prepare_terminalization=lambda: order.append("prepare") if order is not None else None,
    )


def _archive(storage: LocalFilesystemBackend, tenant: uuid.UUID, key: str) -> zipfile.ZipFile:
    with tenant_scope(tenant):
        return zipfile.ZipFile(io.BytesIO(storage.get(key)))


def _rows(archive: zipfile.ZipFile, path: str) -> list[dict]:
    return [json.loads(line) for line in archive.read(path).decode().splitlines() if line]


@pytest.mark.usefixtures("worker_sessions")
def test_archive_holds_every_row_and_file_and_no_secret(owner_engine, storage) -> None:
    with Session(owner_engine) as session:
        org = _organization(session, "Acme", storage)
        other = _organization(session, "Globex", storage)
    run_id, lease_token = _claimed_run(owner_engine, org)
    order: list[str] = []

    export_worker.build_and_publish(
        run_id=run_id, tenant_id=org.tenant, lease=_lease(order), lease_token=lease_token
    )

    with Session(owner_engine) as session:
        run = session.get(TenantDataExport, run_id)
        assert run.status == "completed", run.error
        assert run.archive_key.startswith(f"data-exports/{run_id}/")
        assert run.expires_at is not None and run.file_count == 1
        assert run.unreadable_count == 1
        assert run.work_units_done == run.work_units_total
    assert order == ["prepare"]

    archive = _archive(storage, org.tenant, run.archive_key)
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["format"] == "lodge-organization-export"
    assert manifest["organization_id"] == str(org.tenant)
    tables = {entry["name"]: entry for entry in manifest["tables"]}
    assert tables["tenants"]["rows"] == 1
    assert "hashed_password" in tables["users"]["withheld_columns"]
    assert "secret" in tables["webhook_subscriptions"]["withheld_columns"]
    for entry in manifest["tables"]:
        assert len(_rows(archive, entry["file"])) == entry["rows"]
    assert manifest["totals"]["rows"] == sum(entry["rows"] for entry in manifest["tables"])

    files = {row["id"]: row for row in _rows(archive, "files.jsonl")}
    assert set(files) == {str(org.stored)}
    assert archive.read(files[str(org.stored)]["path"]) == org.payload
    unreadable = _rows(archive, "unreadable.jsonl")
    assert [(row["kind"], row["id"]) for row in unreadable] == [("file", str(org.missing))]

    file_rows = _rows(archive, "tables/files.jsonl")
    assert {row["id"] for row in file_rows} == {str(org.stored), str(org.missing)}
    users = _rows(archive, "tables/users.jsonl")
    assert [row["email"] for row in users] == [org.email]
    assert all("hashed_password" not in row for row in users)
    hooks = _rows(archive, "tables/webhook_subscriptions.jsonl")
    assert len(hooks) == 1 and "secret" not in hooks[0]

    everything = b"".join(archive.read(name) for name in archive.namelist())
    assert WEBHOOK_SECRET.encode() not in everything
    assert b"$2" not in everything and b"argon2" not in everything
    # Nothing from the other organization, not even its name.
    assert other.email.encode() not in everything
    assert b"Globex" not in everything


@pytest.mark.usefixtures("worker_sessions")
def test_archive_is_not_capped(owner_engine, storage, monkeypatch) -> None:
    """Tables stream in fetch batches, and every batch reaches the archive."""

    monkeypatch.setattr(data_export_archive, "_FETCH_ROWS", 7)
    with Session(owner_engine) as session:
        org = _organization(session, "Initech", storage)
        session.add_all(
            [
                FileAsset(
                    project_id=org.project,
                    tenant_id=org.tenant,
                    name=f"row {index}",
                    filename=f"row-{index}.txt",
                    blob_key=f"bulk/{org.tenant}/{index}",
                    size_bytes=0,
                    deleted_at=None,
                )
                for index in range(60)
            ]
        )
        session.commit()
    run_id, lease_token = _claimed_run(owner_engine, org)

    export_worker.build_and_publish(
        run_id=run_id, tenant_id=org.tenant, lease=_lease(), lease_token=lease_token
    )

    with Session(owner_engine) as session:
        run = session.get(TenantDataExport, run_id)
    archive = _archive(storage, org.tenant, run.archive_key)
    assert len(_rows(archive, "tables/files.jsonl")) == 62
    # 60 more blobs are missing; each is listed, none silently dropped.
    assert run.unreadable_count == 61


@pytest.mark.usefixtures("worker_sessions")
def test_dlp_block_stops_the_export_and_keeps_the_audit(owner_engine, storage, monkeypatch) -> None:
    monkeypatch.setattr(settings, "dlp_scan_enabled", True)
    monkeypatch.setattr(settings, "dlp_block_on_findings", True)
    with Session(owner_engine) as session:
        org = _organization(session, "Umbrella", storage)
        session.add(
            FileAsset(
                project_id=org.project,
                tenant_id=org.tenant,
                name="Patient 123-45-6789 intake",
                filename="intake.txt",
                blob_key=f"intake/{org.tenant}",
                size_bytes=0,
            )
        )
        session.commit()
    run_id, lease_token = _claimed_run(owner_engine, org)

    with pytest.raises(DlpBlockedError) as blocked:
        export_worker.build_and_publish(
            run_id=run_id, tenant_id=org.tenant, lease=_lease(), lease_token=lease_token
        )

    assert export_worker.failure_reason(blocked.value) == export_worker.FAILED_DLP
    with tenant_scope(org.tenant):
        assert list(storage.list(export_worker.archive_prefix(run_id))) == []
    with Session(owner_engine) as session:
        audit = session.execute(
            text(
                "SELECT outcome, details FROM audit_log "
                "WHERE event_type = 'dlp.scan' AND target_id = :target"
            ),
            {"target": str(run_id)},
        ).one()
    assert audit.outcome == "failure"
    assert audit.details["findings"]["SSN"] >= 1


@pytest.mark.usefixtures("worker_sessions")
def test_requester_who_lost_admin_access_gets_nothing(owner_engine, storage, monkeypatch) -> None:
    with Session(owner_engine) as session:
        org = _organization(session, "Hooli", storage)
        run, _created = enqueue_data_export(session, tenant_id=org.tenant, actor_id=org.admin)
        session.get(User, org.admin).is_admin = False
        session.commit()
        run_id = run.id

    def no_work(*_args, **_kwargs):
        raise AssertionError("a revoked requester's export must not build")

    monkeypatch.setattr(export_worker, "build_and_publish", no_work)
    export_worker._run_claimed_export(run_id, None)

    with Session(owner_engine) as session:
        run = session.get(TenantDataExport, run_id)
        assert run.status == "failed"
        assert run.error == REQUESTER_NOT_ADMINISTRATOR
        assert run.archive_key is None


@pytest.mark.usefixtures("worker_sessions")
def test_unpublished_archive_is_deleted_when_upload_verification_fails(
    owner_engine, storage, monkeypatch
) -> None:
    with Session(owner_engine) as session:
        org = _organization(session, "Stark", storage)
    run_id, lease_token = _claimed_run(owner_engine, org)

    import backend.modules.object_storage.streaming as streaming

    def broken_verify(*_args, **_kwargs):
        raise OSError("provider detail that must not reach the customer")

    monkeypatch.setattr(streaming, "verify_upload", broken_verify)
    with pytest.raises(OSError):
        export_worker.build_and_publish(
            run_id=run_id, tenant_id=org.tenant, lease=_lease(), lease_token=lease_token
        )

    assert export_worker.failure_reason(OSError("x")) == export_worker.FAILED_GENERIC
    with tenant_scope(org.tenant):
        assert list(storage.list(export_worker.archive_prefix(run_id))) == []
    with Session(owner_engine) as session:
        run = session.exec(select(TenantDataExport).where(TenantDataExport.id == run_id)).one()
        assert run.status == "running" and run.archive_key is None


@pytest.mark.usefixtures("worker_sessions")
def test_a_new_archive_retires_the_previous_one(owner_engine, storage) -> None:
    with Session(owner_engine) as session:
        org = _organization(session, "Hooli", storage)
        other = _organization(session, "Pied", storage)
    runs = {}
    for name, owner in (("first", org), ("other", other), ("second", org)):
        run_id, lease_token = _claimed_run(owner_engine, owner)
        export_worker.build_and_publish(
            run_id=run_id, tenant_id=owner.tenant, lease=_lease(), lease_token=lease_token
        )
        runs[name] = run_id

    with Session(owner_engine) as session:
        first, other_run, second = (
            session.get(TenantDataExport, runs[name]) for name in ("first", "other", "second")
        )
        # Archives pass the storage allowance, so an organization keeps only its newest.
        assert not is_downloadable(first)
        assert is_downloadable(second)
        # Another organization's export is untouched.
        assert is_downloadable(other_run)
