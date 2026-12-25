"""Large connector sync preserves identity, lineage, and complete checked bytes."""

import hashlib
import io
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import select

from backend.core.ingestion.connector_files import upsert_connector_file
from backend.core.ingestion.handlers import GenericFileAssetHandler
from backend.core.ingestion.large_connector_file import stage_connector_file
from backend.core.storage.base import FileInfo
from backend.models.file_asset import FileAsset
from backend.models.file_upload_sessions import FileUploadSession
from backend.models.projects.projects import Project
from backend.modules.object_storage.base import StoredObject
from backend.modules.versions import list_versions


class Storage:
    def __init__(self):
        self.blobs = {}

    def put(self, key, source, *, content_type):
        parts = []
        while part := source.read(3):
            parts.append(part)
        self.blobs[key] = b"".join(parts)
        return StoredObject(key, len(self.blobs[key]), content_type)

    def delete(self, key):
        self.blobs.pop(key, None)


def test_staged_file_cannot_be_adopted_by_another_project(
    db_session, connector, project, monkeypatch
):
    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_file.scan_stream",
        lambda source, _size, **_kw: hashlib.sha256(source.read()).hexdigest(),
    )
    storage = Storage()
    payload = b"checked file"
    staged = stage_connector_file(
        io.BytesIO(payload),
        size=len(payload),
        digest=hashlib.sha256(payload).hexdigest(),
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
        content_type="video/quicktime",
        storage=storage,
        checkpoint=lambda *_: None,
        cancelled=None,
    )
    other = Project(name="Other project", owner_id=project.owner_id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.flush()
    with pytest.raises(ValueError, match="verified connector file"):
        upsert_connector_file(
            db_session,
            project_id=other.id,
            tenant_id=connector.tenant_id,
            connector_id=connector.id,
            source_path="file",
            data=staged,
            filename="game.mov",
            content_type="video/quicktime",
            name="game.mov",
            metadata={},
            object_storage=storage,
        )
    assert db_session.exec(select(FileAsset)).all() == []


@pytest.mark.asyncio
async def test_large_sync_keeps_identity_and_previous_bytes(db_session, connector, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "max_upload_bytes", 4)
    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_sync.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=2 * 1024**3),
    )
    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_file.scan_stream",
        lambda source, _size, **_kw: hashlib.sha256(source.read()).hexdigest(),
    )
    payload = [b"first video"]

    def download(_service, _path, destination, **kwargs):
        kwargs["checkpoint"](0)
        assert kwargs["expected_size"] == len(payload[0])
        assert kwargs["expected_md5"] == hashlib.md5(payload[0], usedforsecurity=False).hexdigest()
        destination.write(payload[0])
        destination.seek(0)
        kwargs["checkpoint"](len(payload[0]))
        return hashlib.sha256(payload[0]).hexdigest()

    monkeypatch.setattr(
        "backend.core.connectors.providers.google_drive.download.download_drive_file_to", download
    )
    monkeypatch.setattr(
        "backend.core.connectors.providers.google_drive.download.verify_drive_file_selection",
        lambda *_args, **_kwargs: None,
    )
    storage = Storage()

    @contextmanager
    def sessions():
        yield db_session

    async def sync():
        info = FileInfo(
            path="drive-file",
            name="game.mov",
            size=len(payload[0]),
            modified_at=datetime.now(timezone.utc),
            mime_type="video/quicktime",
            content_hash=hashlib.md5(payload[0], usedforsecurity=False).hexdigest(),
        )
        result = await GenericFileAssetHandler().handle(
            file_info=info,
            provider=SimpleNamespace(_get_service=lambda: object()),
            connector=connector,
            pipeline=SimpleNamespace(object_storage=storage),
            session_factory=sessions,
        )
        assert result.status == "processed"
        return db_session.get(FileAsset, result.file_id)

    first = await sync()
    original_id, first_key = first.id, first.blob_key
    assert storage.blobs[first_key] == b"first video"
    assert (await sync()).id == original_id
    assert len(storage.blobs) == 1
    payload[0] = b"new video bytes"
    revised = await sync()
    assert revised.id == original_id
    assert revised.blob_key != first_key
    assert storage.blobs[first_key] == b"first video"
    assert storage.blobs[revised.blob_key] == payload[0]
    assert len(list_versions(db_session, "file", original_id)) == 1
    assert len(db_session.exec(select(FileAsset)).all()) == 1
    assert db_session.exec(select(FileUploadSession)).all() == []


@pytest.mark.asyncio
async def test_file_moved_out_of_scope_is_not_registered(db_session, connector, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "max_upload_bytes", 4)
    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_sync.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=2 * 1024**3),
    )
    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_file.scan_stream",
        lambda source, _size, **_kw: hashlib.sha256(source.read()).hexdigest(),
    )
    payload = b"first video"

    def download(_service, _path, destination, **_kwargs):
        destination.write(payload)
        destination.seek(0)
        return hashlib.sha256(payload).hexdigest()

    checks = []

    def verify(*_args, **_kwargs):
        checks.append(True)
        if len(checks) == 2:
            raise ValueError("The Drive file is no longer in the selected folders")

    monkeypatch.setattr(
        "backend.core.connectors.providers.google_drive.download.download_drive_file_to", download
    )
    monkeypatch.setattr(
        "backend.core.connectors.providers.google_drive.download.verify_drive_file_selection",
        verify,
    )
    storage = Storage()

    @contextmanager
    def sessions():
        yield db_session

    info = FileInfo(
        path="drive-file",
        name="game.mov",
        size=len(payload),
        modified_at=datetime.now(timezone.utc),
        mime_type="video/quicktime",
        content_hash=hashlib.md5(payload, usedforsecurity=False).hexdigest(),
    )
    with pytest.raises(ValueError, match="no longer in the selected folders"):
        await GenericFileAssetHandler().handle(
            file_info=info,
            provider=SimpleNamespace(_get_service=lambda: object()),
            connector=connector,
            pipeline=SimpleNamespace(object_storage=storage),
            session_factory=sessions,
        )
    assert storage.blobs == {}
    assert db_session.exec(select(FileAsset)).all() == []
    assert db_session.exec(select(FileUploadSession)).all() == []


@pytest.mark.asyncio
async def test_interrupted_scan_retains_and_releases_cleanup_evidence(
    db_session, connector, monkeypatch
):
    from backend.config import settings
    from backend.core.security.azure_malware import PendingScan

    monkeypatch.setattr(settings, "max_upload_bytes", 4)
    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_sync.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=2 * 1024**3),
    )
    payload = b"first video"
    pending = PendingScan(
        blob_name=f"scans/{uuid.uuid4()}",
        etag="etag",
        sha256=hashlib.sha256(payload).hexdigest(),
        size=len(payload),
        started_at=datetime.now(timezone.utc).isoformat(),
    )
    deleted = []

    def scan(_source, size, *, progress, on_scan_allocated, **_kwargs):
        on_scan_allocated(pending.blob_name)
        progress("waiting_for_scan", size, pending.as_payload())
        owner = db_session.exec(select(FileUploadSession)).one()
        assert owner.finalization_context["scan_blob"] == pending.blob_name
        assert owner.finalization_context["pending_scan"] == pending.as_payload()
        raise RuntimeError("scan interrupted")

    def download(_service, _path, destination, **_kwargs):
        destination.write(payload)
        destination.seek(0)
        return hashlib.sha256(payload).hexdigest()

    monkeypatch.setattr("backend.core.ingestion.large_connector_file.scan_stream", scan)
    monkeypatch.setattr("backend.core.security.azure_malware.delete_scan", deleted.append)
    monkeypatch.setattr(
        "backend.core.connectors.providers.google_drive.download.download_drive_file_to", download
    )
    monkeypatch.setattr(
        "backend.core.connectors.providers.google_drive.download.verify_drive_file_selection",
        lambda *_args, **_kwargs: None,
    )

    @contextmanager
    def sessions():
        yield db_session

    info = FileInfo(
        path="drive-file",
        name="game.mov",
        size=len(payload),
        modified_at=datetime.now(timezone.utc),
        mime_type="video/quicktime",
        content_hash=hashlib.md5(payload, usedforsecurity=False).hexdigest(),
    )
    with pytest.raises(RuntimeError, match="scan interrupted"):
        await GenericFileAssetHandler().handle(
            file_info=info,
            provider=SimpleNamespace(_get_service=lambda: object()),
            connector=connector,
            pipeline=SimpleNamespace(object_storage=Storage()),
            session_factory=sessions,
        )
    assert deleted == [pending]
    assert db_session.exec(select(FileUploadSession)).all() == []
