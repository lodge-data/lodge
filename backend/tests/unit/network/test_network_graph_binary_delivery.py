import gzip
import threading
import uuid

from cryptography.fernet import Fernet

from backend.api.network.binary_delivery import (
    StoredArtifactBody,
    http_response_for_body,
    iter_stored_artifact,
)
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.modules.object_storage import (
    ChunkedAesGcmCipher,
    EncryptingBackend,
    LocalFilesystemBackend,
)
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend


class _Storage:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.get_called = False

    def get(self, _key: str) -> bytes:
        self.get_called = True
        raise AssertionError("streaming delivery must not call storage.get")

    def download_to(self, _key: str, destination) -> int:
        for offset in range(0, len(self.payload), 3):
            destination.write(self.payload[offset : offset + 3])
        return len(self.payload)


class _TenantStorage(_Storage):
    def __init__(self, payload: bytes, tenant_id: uuid.UUID) -> None:
        super().__init__(payload)
        self.tenant_id = tenant_id
        self.observed_tenant: uuid.UUID | None = None

    def download_to(self, _key: str, destination) -> int:
        self.observed_tenant = get_tenant_id()
        assert self.observed_tenant == self.tenant_id
        return super().download_to(_key, destination)


def test_artifact_delivery_streams_with_bounded_storage_read() -> None:
    payload = b"packed graph" * 10
    storage = _Storage(payload)
    body = StoredArtifactBody("graph.bin", len(payload))

    assert b"".join(iter_stored_artifact(storage, body)) == payload
    assert storage.get_called is False


def test_artifact_delivery_compresses_incrementally() -> None:
    payload = b"packed graph" * 10_000
    storage = _Storage(payload)
    body = StoredArtifactBody("graph.bin", len(payload))

    compressed = b"".join(iter_stored_artifact(storage, body, gzip_encoded=True))

    assert gzip.decompress(compressed) == payload


def test_http_response_uses_streaming_response_for_stored_artifact() -> None:
    storage = _Storage(b"payload")
    response = http_response_for_body(
        StoredArtifactBody("graph.bin", 7),
        status_code=200,
        media_type="application/octet-stream",
        headers={"ETag": '"digest"'},
        storage=storage,
    )

    assert response.__class__.__name__ == "StreamingResponse"
    assert response.headers["etag"] == '"digest"'


def test_artifact_delivery_propagates_tenant_scope_to_provider_thread() -> None:
    tenant_id = uuid.uuid4()
    storage = _TenantStorage(b"payload", tenant_id)
    body = StoredArtifactBody("graph.bin", 7, tenant_id=tenant_id)

    assert b"".join(iter_stored_artifact(storage, body)) == b"payload"
    assert storage.observed_tenant == tenant_id


def test_artifact_delivery_rejects_changed_object_size() -> None:
    storage = _Storage(b"payload")
    iterator = iter_stored_artifact(
        storage,
        StoredArtifactBody("graph.bin", 8),
    )

    try:
        b"".join(iterator)
    except RuntimeError as exc:
        assert "changed during delivery" in str(exc)
    else:
        raise AssertionError("changed artifact size must fail delivery")


def test_artifact_delivery_stops_provider_after_consumer_close() -> None:
    stopped = threading.Event()
    finished = threading.Event()

    class SlowStorage(_Storage):
        def download_to(self, _key: str, destination) -> int:
            try:
                for _ in range(100):
                    destination.write(b"x")
                stopped.set()
                return 100
            finally:
                finished.set()

    storage = SlowStorage(b"")
    iterator = iter_stored_artifact(storage, StoredArtifactBody("graph.bin", 100))
    next(iterator)
    iterator.close()

    assert stopped.wait(2) is False
    assert finished.wait(2) is True


def test_artifact_delivery_preserves_plaintext_size_through_encryption(
    tmp_path,
) -> None:
    tenant_id = uuid.uuid4()
    # The production path uses the same composed tenant/encryption wrappers
    # with a configured key; this only supplies test setup.
    encoded_key = Fernet.generate_key()
    storage = TenantScopedBackend(
        EncryptingBackend(
            LocalFilesystemBackend(tmp_path),
            ChunkedAesGcmCipher(encoded_key, chunk_bytes=32),
        )
    )
    payload = b"full graph artifact" * 100
    with tenant_scope(tenant_id):
        stored = storage.put("graph.bin", payload)
        assert storage.stored_size("graph.bin") != len(payload)
        body = StoredArtifactBody("graph.bin", stored.size, tenant_id=tenant_id)
        assert b"".join(iter_stored_artifact(storage, body)) == payload
    response = http_response_for_body(
        body,
        status_code=200,
        media_type="application/octet-stream",
        headers={"Content-Length": str(len(payload))},
        storage=storage,
    )
    assert response.headers["content-length"] == str(len(payload))
