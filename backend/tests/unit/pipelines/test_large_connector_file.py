"""Large connector files must be scanned and saved without changing bytes."""

import hashlib
import io
import uuid

import pytest

from backend.core.ingestion.large_connector_file import stage_connector_file
from backend.modules.object_storage.base import StoredObject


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


def _stage(source, storage, monkeypatch, scan=None):
    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_file.scan_stream",
        scan or (lambda stream, _size, **_kwargs: hashlib.sha256(stream.read()).hexdigest()),
    )
    return stage_connector_file(
        source,
        size=11,
        digest=hashlib.sha256(b"hello world").hexdigest(),
        project_id=uuid.uuid4(),
        tenant_id=None,
        content_type="video/quicktime",
        storage=storage,
        checkpoint=lambda *_: None,
        cancelled=None,
    )


def test_stages_only_complete_scanned_bytes(monkeypatch):
    storage = Storage()
    staged = _stage(io.BytesIO(b"hello world"), storage, monkeypatch)
    staged.require_verified(staged.project_id, staged.tenant_id)
    with pytest.raises(ValueError, match="verified connector file"):
        staged.require_verified(uuid.uuid4(), staged.tenant_id)
    assert storage.blobs[staged.key] == b"hello world"


def test_stages_through_real_encrypted_storage(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    from backend.modules.object_storage.cipher import ChunkedAesGcmCipher
    from backend.modules.object_storage.encrypted import EncryptingBackend
    from backend.modules.object_storage.local import LocalFilesystemBackend

    storage = EncryptingBackend(
        LocalFilesystemBackend(tmp_path), ChunkedAesGcmCipher(Fernet.generate_key())
    )
    staged = _stage(io.BytesIO(b"hello world"), storage, monkeypatch)
    assert storage.get(staged.key) == b"hello world"
    assert (tmp_path / staged.key).read_bytes() != b"hello world"


def test_rejects_mismatched_scanner_hash_without_saving(monkeypatch):
    storage = Storage()
    with pytest.raises(ValueError, match="scanner received different bytes"):
        _stage(io.BytesIO(b"hello world"), storage, monkeypatch, lambda *_a, **_k: "0" * 64)
    assert storage.blobs == {}


def test_scanner_refusal_never_saves_source(monkeypatch):
    from backend.core.security.malware import MalwareDetectedError

    def refuse(*_args, **_kwargs):
        raise MalwareDetectedError("blocked")

    storage = Storage()
    with pytest.raises(MalwareDetectedError):
        _stage(io.BytesIO(b"hello world"), storage, monkeypatch, refuse)
    assert storage.blobs == {}


def test_deletes_blob_if_source_changes_after_scan(monkeypatch):
    storage = Storage()
    source = io.BytesIO(b"hello world")

    def scan(stream, *_args, **_kwargs):
        digest = hashlib.sha256(stream.read()).hexdigest()
        stream.seek(0)
        stream.write(b"HELLO world")
        stream.seek(0)
        return digest

    with pytest.raises(ValueError, match="differs from the checked source"):
        _stage(source, storage, monkeypatch, scan)
    assert storage.blobs == {}


@pytest.mark.asyncio
async def test_large_import_waits_for_disk_slot_and_can_be_cancelled(monkeypatch, tmp_path):
    from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
    from backend.core.ingestion.large_connector_sync import _large_file_slot

    monkeypatch.setattr(
        "backend.core.ingestion.large_connector_sync.tempfile.gettempdir", lambda: str(tmp_path)
    )
    waiting = []
    cancelled = False

    async def second_import():
        async with _large_file_slot(lambda: cancelled, waiting.append, 123):
            raise AssertionError("cancelled import acquired the disk slot")

    import asyncio

    async with _large_file_slot(None, None, 123):
        task = asyncio.create_task(second_import())
        await asyncio.sleep(0.05)
        assert waiting[0]["status"] == "Waiting for transfer space"
        cancelled = True
        with pytest.raises(SyncCancelledError):
            await task

    async with _large_file_slot(None, None, 123):
        pass
