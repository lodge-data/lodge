"""Deferred uploads retain ownership, authority, cancellation and exact bytes."""

import uuid
from hashlib import sha256
from itertools import count
from types import SimpleNamespace

import pytest

from backend.models.file_asset import FileAsset
from backend.models.file_upload_sessions import FileUploadSession
from backend.tests.api.apps.test_file_chunked_upload import (
    _open_session,  # noqa: F401
    _send_chunk,
)
from backend.tests.support.file_upload_worker import worker as worker
from backend.workers.documents import file_upload

pytestmark = pytest.mark.integration


def staged(client, project, data=b"a complete game"):
    opened = _open_session(client, project, size_bytes=len(data))
    assert opened.status_code == 201, opened.text
    identifier = opened.json()["id"]
    sent = _send_chunk(client, project, identifier, 0, data)
    assert sent.status_code == 200, sent.text
    return identifier


def url(project, identifier):
    return f"/api/projects/{project.id}/files/upload/sessions/{identifier}"


def test_worker_saves_exact_bytes_and_durable_creation_receipt(
    admin_client, project, worker, db_session
):
    identifier = staged(admin_client, project)
    queued = admin_client.post(url(project, identifier) + "/finalize")
    assert queued.status_code == 202, queued.text
    assert len(worker) == 1
    assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    progress = admin_client.get(url(project, identifier)).json()
    assert progress["status"] == "completed", progress
    assert progress["completed_file"]["id"] == progress["file_id"]
    file = db_session.get(FileAsset, uuid.UUID(progress["file_id"]))
    assert file.content_hash == sha256(b"a complete game").hexdigest()
    assert file.created_by is not None
    again = admin_client.post(url(project, identifier) + "/finalize")
    assert again.json()["completed_file"] == progress["completed_file"]
    assert len(worker) == 1


def test_cancelled_queue_cannot_produce_an_asset(admin_client, project, worker, db_session):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    assert admin_client.delete(url(project, identifier)).status_code == 204
    assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "aborted" and row.file_id is None


def test_revoked_user_cannot_finish_a_queued_upload(
    admin_client, project, worker, db_session, admin_user
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    admin_user.is_active = False
    db_session.add(admin_user)
    db_session.commit()
    with pytest.raises(PermissionError, match="no longer has access"):
        file_upload.execute_upload(uuid.UUID(identifier))
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "failed" and row.file_id is None
    assert "no longer has access" in row.error_message


def test_raw_chunks_never_create_a_payload_tempfile(admin_client, project, monkeypatch):
    import tempfile

    data = b"game" * (512 * 1024)
    identifier = _open_session(admin_client, project, size_bytes=len(data)).json()["id"]

    def disk_forbidden(*args, **kwargs):
        pytest.fail("Upload payload attempted to spill to disk")

    monkeypatch.setattr(tempfile, "TemporaryFile", disk_forbidden)
    response = admin_client.put(
        url(project, identifier) + "/chunks/0",
        content=data,
        headers={
            "Content-Type": "application/octet-stream",
            "X-Lodge-SHA256": sha256(data).hexdigest(),
        },
    )
    assert response.status_code == 200, response.text
    checksums = admin_client.get(url(project, identifier) + "/checksums")
    assert checksums.json() == [sha256(data).hexdigest()]
    limits = admin_client.get(f"/api/projects/{project.id}/files/upload/limits").json()
    assert set(limits) == {
        "max_file_bytes",
        "chunk_bytes",
        "direct_upload_bytes",
        "session_ttl_seconds",
    }
    assert all(type(value) is int and value > 0 for value in limits.values())
    mismatch = _send_chunk(admin_client, project, identifier, 0, b"wrong")
    assert mismatch.status_code == 409


def test_legacy_multipart_chunks_also_remain_in_memory(admin_client, project, monkeypatch):
    import tempfile

    data = b"game" * (512 * 1024)
    identifier = _open_session(admin_client, project, size_bytes=len(data)).json()["id"]
    monkeypatch.setattr(
        tempfile, "TemporaryFile", lambda *a, **kw: pytest.fail("Payload spilled to disk")
    )
    response = _send_chunk(admin_client, project, identifier, 0, data)
    assert response.status_code == 200, response.text


def test_broker_failure_preserves_recoverable_session(
    admin_client, project, worker, monkeypatch, db_session
):
    identifier = staged(admin_client, project)

    def unavailable(*args):
        raise ConnectionError("broker unavailable")

    monkeypatch.setattr(file_upload.finalize_file_upload, "send", unavailable)
    response = admin_client.post(url(project, identifier) + "/finalize")
    assert response.status_code == 503
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "finalizing" and row.received_bytes == row.size_bytes
    file_upload.execute_upload(row.id)
    assert admin_client.get(url(project, identifier)).json()["status"] == "completed"


def test_cloud_scan_yields_the_worker_and_only_clean_exact_bytes_are_saved(
    admin_client,
    project,
    worker,
    monkeypatch,
    db_session,
):
    from types import SimpleNamespace

    from backend.config import settings
    from backend.core.security import azure_malware
    from backend.tests.unit.access.test_azure_malware import Blob

    blob = Blob([None, "No threats found"])
    service = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(azure_malware, "_quarantine_blob", lambda *args: (service, blob))

    def download(**options):
        assert options["etag"] == blob.etag
        return SimpleNamespace(chunks=lambda: iter([blob.payload]))

    blob.download_blob = download
    monkeypatch.setattr(file_upload, "MAX_SCAN_BYTES", 1)
    monkeypatch.setattr(settings, "malware_large_file_backend", "azure_defender")
    monkeypatch.setattr(settings, "malware_scan_required", True)
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    assert file_upload.execute_upload(uuid.UUID(identifier)) is True
    assert file_upload.execute_upload(uuid.UUID(identifier)) is True
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "finalizing" and row.lease_token is None
    assert row.attempt_count == 0 and row.file_id is None
    assert file_upload.execute_upload(row.id) is False
    progress = admin_client.get(url(project, identifier)).json()
    assert progress["status"] == "completed", progress
    assert blob.deleted
    saved = db_session.get(FileAsset, uuid.UUID(progress["file_id"]))
    assert saved.content_hash == sha256(blob.payload).hexdigest()
    assert saved.extra_metadata["scan"]["result"] == "clean"
    assert progress["processed_bytes"] == 2 * row.size_bytes
    db_session.refresh(row)
    assert row.work_units_done == 2 * row.size_bytes


@pytest.mark.parametrize("interruption", ["shutdown", "time_limit"])
def test_interrupted_actor_hands_its_owned_upload_back_to_recovery(
    admin_client,
    project,
    worker,
    monkeypatch,
    db_session,
    interruption,
):
    from dramatiq.middleware import Shutdown, TimeLimitExceeded

    from backend.workers import runtime

    reason = Shutdown if interruption == "shutdown" else TimeLimitExceeded
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    authorize = file_upload.authorize_upload

    def interrupted(*args):
        raise reason()

    monkeypatch.setattr(file_upload, "authorize_upload", interrupted)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    with pytest.raises(reason):
        file_upload.finalize_file_upload.fn(identifier)
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "finalizing" and row.lease_token is None
    assert row.file_id is None and row.received_bytes == row.size_bytes
    monkeypatch.setattr(file_upload, "authorize_upload", authorize)
    file_upload.finalize_file_upload.fn(identifier)
    assert admin_client.get(url(project, identifier)).json()["status"] == "completed"


@pytest.mark.parametrize("change", ["revoked", "expired", "scope_removed", "project_removed"])
def test_worker_rechecks_the_exact_api_key_before_persisting(
    client,
    project,
    worker,
    db_session,
    admin_user,
    monkeypatch,
    change,
):
    from datetime import timedelta

    from sqlmodel import select

    from backend.models.access.api_keys import ApiKey
    from backend.models.base import utcnow
    from backend.modules.metering.request_admission import admission
    from backend.tests.api.access.oauth_mcp_support import issue_key

    monkeypatch.setattr(admission, "_ensure_maintenance", lambda: None)
    token = issue_key(db_session, admin_user, ["write:documents"])
    key = db_session.exec(select(ApiKey).where(ApiKey.user_id == admin_user.id)).first()
    client.headers["Authorization"] = f"Bearer {token}"
    identifier = staged(client, project)
    assert client.get(url(project, identifier)).status_code == 200
    queued = client.post(url(project, identifier) + "/finalize")
    assert queued.status_code == 202, queued.text
    if change == "revoked":
        key.revoked_at = utcnow()
    elif change == "expired":
        key.expires_at = utcnow() - timedelta(seconds=1)
    elif change == "scope_removed":
        key.scopes = []
    else:
        key.project_ids = []
    db_session.add(key)
    db_session.commit()
    with pytest.raises(PermissionError, match="no longer authorized"):
        file_upload.execute_upload(uuid.UUID(identifier))
    db_session.expire_all()
    saved = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert saved.status == "failed" and saved.file_id is None


def test_file_and_video_metadata_retain_fifty_gb_sizes(db_session, project, admin_user):
    from sqlalchemy import BigInteger

    from backend.core.files.persistence import create_registered_file_asset
    from backend.models.video import VideoAsset

    assert isinstance(FileAsset.__table__.c.size_bytes.type, BigInteger)
    assert isinstance(VideoAsset.__table__.c.size_bytes.type, BigInteger)
    file = create_registered_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=admin_user.id,
        filename="broadcast.mp4",
        content_type="video/mp4",
        size_bytes=50_000_000_000,
    )
    video = VideoAsset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_file_id=file.id,
        name=file.name,
        content_type=file.content_type,
        size_bytes=file.size_bytes,
        created_by=admin_user.id,
    )
    db_session.add(video)
    db_session.flush()
    db_session.refresh(file)
    db_session.refresh(video)
    assert file.size_bytes == video.size_bytes == 50_000_000_000


@pytest.mark.parametrize(
    ("filename", "content_type", "status"),
    [
        ("game.mp4", "video/mp4", 200),
        ("rows.csv", "text/csv", 413),
        ("report.pdf", "application/pdf", 413),
    ],
)
def test_large_file_promotion_never_reads_the_complete_broadcast(
    admin_client, project, admin_user, db_session, monkeypatch, filename, content_type, status
):
    from backend.core.files import create_registered_file_asset
    from backend.models.video import VideoAsset

    file = create_registered_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=admin_user.id,
        filename=filename,
        content_type=content_type,
        size_bytes=50_000_000_000,
    )
    file.blob_key = f"verification/{uuid.uuid4()}"
    db_session.add(file)
    db_session.commit()

    reads = []

    def refuse(*args, **kwargs):
        reads.append(True)
        return b""

    monkeypatch.setattr("backend.api.files.promote.read_blob", refuse)
    response = admin_client.post(f"/api/projects/{project.id}/files/{file.id}/promote")
    assert not reads, "Promotion attempted to read a complete 50 GB object"
    assert response.status_code == status, response.text
    if status == 200:
        video = db_session.get(VideoAsset, uuid.UUID(response.json()["assets"][0]["id"]))
        assert video.size_bytes == 50_000_000_000 and video.source_file_id == file.id


def test_shutdown_after_blob_write_removes_the_uncommitted_file(
    admin_client,
    project,
    worker,
    db_session,
    monkeypatch,
):
    from dramatiq.middleware import Shutdown

    from backend.modules.object_storage import get_object_storage

    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    storage = get_object_storage()
    put = storage.put
    written = []

    def interrupted(key, *args, **kwargs):
        put(key, *args, **kwargs)
        written.append(key)
        raise Shutdown()

    monkeypatch.setattr(storage, "put", interrupted)
    with pytest.raises(Shutdown):
        file_upload.execute_upload(uuid.UUID(identifier))
    assert written
    assert all(not storage.exists(key) for key in written)
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "finalizing" and row.file_id is None


def test_cancel_releases_a_scan_already_waiting_in_quarantine(
    admin_client,
    project,
    worker,
    db_session,
    monkeypatch,
):
    from backend.core.security import azure_malware
    from backend.models.base import utcnow

    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    pending = azure_malware.PendingScan(
        "scans/" + str(uuid.uuid4()),
        '"version"',
        sha256(b"a complete game").hexdigest(),
        row.size_bytes,
        utcnow().isoformat(),
    )
    row.finalization_context = {**row.finalization_context, "pending_scan": pending.as_payload()}
    db_session.add(row)
    db_session.commit()
    deleted = []
    monkeypatch.setattr(azure_malware, "delete_scan", deleted.append)
    assert admin_client.delete(url(project, identifier)).status_code == 204
    assert deleted == [pending]


def test_principal_recovery_uses_the_recorded_uploader_without_system_access(
    admin_client,
    project,
    worker,
    admin_user,
    monkeypatch,
    session_factory,
):
    import os
    from types import SimpleNamespace

    from backend.workers import access_context, runtime
    from backend.workers.principal_recovery import recover_job_principal

    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", session_factory)
    token = access_context._mode.set("principal")
    try:
        principal = recover_job_principal(
            SimpleNamespace(actor_name="finalize_file_upload", args=[identifier])
        )
        assert principal.principal_id == str(admin_user.id) and principal.kind == "user"
        assert not access_context.system_access_active()
    finally:
        access_context._mode.reset(token)


def test_branch_upload_cannot_be_finalized_or_cancelled_from_main(
    admin_client,
    project,
    worker,
    admin_user,
    db_session,
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Review upload",
        created_by=admin_user.id,
    )
    db_session.add(branch)
    db_session.commit()
    branch_id = branch.id
    admin_client.headers["X-Lodge-Branch-Id"] = str(branch_id)
    identifier = staged(admin_client, project)
    del admin_client.headers["X-Lodge-Branch-Id"]
    assert admin_client.get(url(project, identifier)).status_code == 404
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 404
    assert admin_client.delete(url(project, identifier)).status_code == 404
    admin_client.headers["X-Lodge-Branch-Id"] = str(branch_id)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    with selected_branch_scope(branch_id):
        file_upload.execute_upload(uuid.UUID(identifier))
    progress = admin_client.get(url(project, identifier)).json()
    assert progress["status"] == "completed", progress


def test_replayed_stage_advances_work_clock_and_keeps_api_progress_logical(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    previous = row.size_bytes + 7
    row.work_units_done = previous
    db_session.add(row)
    db_session.commit()
    publish = file_upload.report_progress
    advanced = []
    clock = count(step=2)
    monkeypatch.setattr(file_upload, "time", SimpleNamespace(monotonic=lambda: next(clock)))

    def observe(*args, **kwargs):
        assert kwargs["done"] >= previous, "Replayed work must not move the clock backwards"
        moved = publish(*args, **kwargs)
        if kwargs["done"] > previous:
            advanced.append(moved)
        return moved

    monkeypatch.setattr(file_upload, "report_progress", observe)
    file_upload.execute_upload(row.id)
    db_session.refresh(row)
    assert any(advanced), "Replayed bytes must advance the liveness clock"
    assert row.work_units_done == previous + 2 * row.size_bytes
    progress = admin_client.get(url(project, identifier)).json()
    assert progress["processed_bytes"] == 2 * row.size_bytes
