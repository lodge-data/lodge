"""Encrypted uploads never spool the complete object onto the worker disk."""

import io

import pytest
from cryptography.fernet import Fernet

from backend.modules.object_storage import (
    ChunkedAesGcmCipher,
    EncryptingBackend,
    LocalFilesystemBackend,
)

pytestmark = pytest.mark.unit


def test_chunked_cipher_streams_without_a_temporary_payload_file(tmp_path, monkeypatch):
    import backend.modules.object_storage.encrypted as module

    def refuse(*args, **kwargs):
        raise AssertionError("encrypted upload attempted a temporary payload file")

    monkeypatch.setattr(module.tempfile, "SpooledTemporaryFile", refuse)
    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key()))
    payload = b"video bytes" * 500_000
    result = backend.put("file.bin", io.BytesIO(payload))
    assert result.size == len(payload)
    assert backend.get("file.bin") == payload


def test_source_failure_cannot_leave_a_short_encrypted_object(tmp_path):
    class FailingSource(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise RuntimeError("source disconnected")
            return super().read(size)

    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key()))
    with pytest.raises(RuntimeError, match="source disconnected"):
        backend.put("file.bin", FailingSource(b"x" * 2_000_000))
    assert not raw.exists("file.bin")


def test_storage_failure_stops_the_encryption_producer(tmp_path, monkeypatch):
    raw = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(raw, ChunkedAesGcmCipher(Fernet.generate_key()))

    def refuse(*args, **kwargs):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(raw, "put", refuse)
    with pytest.raises(RuntimeError, match="storage unavailable"):
        backend.put("file.bin", io.BytesIO(b"x" * 2_000_000))


def test_factory_upload_carries_its_length_through_quota_without_disk(tmp_path, monkeypatch):
    import tempfile

    from backend.config import settings
    from backend.modules.object_storage import factory
    from backend.modules.object_storage.streaming import SizedStream

    def refuse(*args, **kwargs):
        pytest.fail("The production storage wrapper stack attempted payload spooling")

    raw = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(factory, "AzureBlobBackend", lambda **kwargs: raw)
    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", refuse)
    cfg = settings.model_copy(
        update={
            "object_storage_backend": "azure",
            "object_storage_tenant_scoped": False,
            "object_storage_encryption_key": Fernet.generate_key().decode(),
        }
    )
    backend = factory.get_object_storage(cfg)

    class Source(io.RawIOBase):
        def __init__(self):
            self.left = 12_345_678

        def readable(self):
            return True

        def read(self, size=-1):
            assert 0 < size <= 8 * 1024 * 1024
            data = b"x" * min(self.left, size, 7777)
            self.left -= len(data)
            return data

    source = Source()
    result = backend.put("broadcast.bin", SizedStream(source, source.left))
    assert result.size == 12_345_678
    assert backend.range_reader("broadcast.bin").read(12_345_600, 78) == b"x" * 78
    assert backend.get("broadcast.bin") == b"x" * 12_345_678


@pytest.mark.parametrize("size", [0, 1, 1024 * 1024, 1024 * 1024 + 1])
def test_encrypted_length_matches_full_and_short_source_reads(size):
    cipher = ChunkedAesGcmCipher(Fernet.generate_key())

    class ShortSource(io.BytesIO):
        def read(self, count=-1):
            return super().read(min(count, 1337))

    sink = io.BytesIO()
    cipher.encrypt_stream(ShortSource(b"x" * size), sink)
    assert len(sink.getvalue()) == cipher.encrypted_size(size)
    assert cipher.decrypt(sink.getvalue()) == b"x" * size


def test_a_provider_that_stops_early_cannot_bypass_the_declared_length(tmp_path):
    from backend.modules.object_storage.base import StoredObject
    from backend.modules.object_storage.quota import StorageQuotaBackend
    from backend.modules.object_storage.streaming import SizedStream, StreamSizeMismatchError

    class ShortConsumer(LocalFilesystemBackend):
        def put(self, key, data, **kwargs):
            first = data.read(3)
            super().put(key, first, **kwargs)
            return StoredObject(key=key, size=len(first), content_type=None)

    raw = ShortConsumer(tmp_path)
    backend = StorageQuotaBackend(raw, max_bytes=100)
    with pytest.raises(StreamSizeMismatchError):
        backend.put("short.bin", SizedStream(io.BytesIO(b"complete"), 8))
    assert not raw.exists("short.bin")
