"""Portable archive streams retain complete bytes, scope, integrity and cancellation."""

import hashlib
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from types import SimpleNamespace

import pytest

from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.blob_stream import CHUNK_BYTES, ObjectReadStream
from backend.modules.object_storage.base import StoredObject
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.streaming import CheckedFile, verify_upload


def test_archive_stream_preserves_large_original_bytes_and_records_full_digest():
    payload = bytes(range(256)) * 65537
    reads = []

    class Source(io.BytesIO):
        def read(self, size=-1):
            assert 0 < size <= CHUNK_BYTES
            reads.append(size)
            return super().read(size)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        writer = ArchiveWriter(archive, lambda: None)
        writer.stream("original.bin", Source(payload))
    with zipfile.ZipFile(buffer) as archive:
        assert archive.read("original.bin") == payload
    assert len(reads) > 2
    assert writer.members == [
        {
            "path": "original.bin",
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    ]


@pytest.mark.parametrize("package", [False, True])
def test_provider_thread_keeps_actual_admission_and_cancel_context(package):
    scope = ContextVar("archive_test_scope", default=None)
    ticks = []

    def checkpoint():
        assert scope.get() == "admitted-viewer"
        ticks.append(True)
        if len(ticks) > 1:
            raise InterruptedError("Persisted cancel request")

    class Reader:
        size = 32

        def read(self, offset, length):
            assert scope.get() == "admitted-viewer"
            return b"x" * length

    token = scope.set("admitted-viewer")
    try:
        stream = (
            CheckedFile(io.BytesIO(b"x" * 32), checkpoint)
            if package
            else ObjectReadStream(Reader(), checkpoint)
        )
    finally:
        scope.reset(token)
    with stream, ThreadPoolExecutor(max_workers=1) as provider:
        assert provider.submit(stream.read, 8).result() == b"x" * 8
        with pytest.raises(InterruptedError, match="Persisted cancel request"):
            provider.submit(stream.read, 8).result()
    assert scope.get() is None


def test_short_object_never_records_a_successful_archive_member():
    reader = SimpleNamespace(size=20, read=lambda offset, size: b"short")
    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        writer = ArchiveWriter(archive, lambda: None)
        with ObjectReadStream(reader, lambda: None) as stream:
            with pytest.raises(IOError, match="incomplete"):
                writer.stream("original.bin", stream)
        assert writer.members == []


def test_unknown_cloud_upload_size_is_checked_against_actual_destination(tmp_path):
    storage = LocalFilesystemBackend(tmp_path)
    payload = b"Complete original" * 10000
    storage.put("immutable", payload)
    receipt = StoredObject(key="immutable", size=-1, content_type=None)
    assert verify_upload(storage, "immutable", receipt, len(payload)) == len(payload)
    with pytest.raises(IOError, match="incomplete"):
        verify_upload(storage, "immutable", receipt, len(payload) + 1)
    with pytest.raises(IOError, match="incomplete"):
        verify_upload(storage, "other-key", receipt, len(payload))


@pytest.mark.parametrize("mismatch", ["sha256", "size"])
def test_archive_blob_checks_original_expected_bytes(mismatch, monkeypatch, tmp_path):
    storage = LocalFilesystemBackend(tmp_path)
    payload = b"Complete immutable bytes" * 10000
    storage.put("original", payload)
    monkeypatch.setattr(
        "backend.modules.library.transfers.archive_io.get_object_storage", lambda: storage
    )
    with zipfile.ZipFile(io.BytesIO(), "w") as archive:
        writer = ArchiveWriter(archive, lambda: None)
        with pytest.raises(IOError, match="incomplete"):
            writer.blob(
                "original.bin",
                "original",
                expected_sha256="0" * 64
                if mismatch == "sha256"
                else hashlib.sha256(payload).hexdigest(),
                expected_size=len(payload) + (mismatch == "size"),
            )
