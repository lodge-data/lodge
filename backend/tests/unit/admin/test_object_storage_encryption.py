"""Unit tests for Fernet-backed at-rest encryption + wrapping backend."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from backend.modules.object_storage import (
    ChunkedAesGcmCipher,
    CipherError,
    DecryptionError,
    EncryptingBackend,
    FernetCipher,
    LocalFilesystemBackend,
    ObjectNotFoundError,
    ObjectStorageError,
    get_object_storage,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def fernet_key() -> str:
    return Fernet.generate_key().decode("ascii")


class TestFernetCipher:
    def test_round_trip(self, fernet_key: str) -> None:
        cipher = FernetCipher(fernet_key)
        plain = b"secret payload bytes"
        ct = cipher.encrypt(plain)
        assert ct != plain
        assert cipher.decrypt(ct) == plain

    def test_ciphertext_hides_plaintext(self, fernet_key: str) -> None:
        # Even a short plaintext shouldn't appear verbatim in
        # the ciphertext — Fernet prepends a version byte + IV
        # so the plaintext is never byte-identical to any prefix
        # of the output.
        cipher = FernetCipher(fernet_key)
        plain = b"canary-string-should-not-appear"
        ct = cipher.encrypt(plain)
        assert plain not in ct

    def test_different_encrypt_calls_produce_different_ciphertexts(self, fernet_key: str) -> None:
        # Fernet uses a random IV per encrypt — same plaintext
        # under same key yields distinct ciphertexts.
        cipher = FernetCipher(fernet_key)
        ct_a = cipher.encrypt(b"same")
        ct_b = cipher.encrypt(b"same")
        assert ct_a != ct_b
        assert cipher.decrypt(ct_a) == b"same"
        assert cipher.decrypt(ct_b) == b"same"

    def test_wrong_key_raises(self, fernet_key: str) -> None:
        cipher_a = FernetCipher(fernet_key)
        cipher_b = FernetCipher(Fernet.generate_key().decode("ascii"))
        ct = cipher_a.encrypt(b"payload")
        with pytest.raises(DecryptionError):
            cipher_b.decrypt(ct)

    def test_tampered_ciphertext_raises(self, fernet_key: str) -> None:
        cipher = FernetCipher(fernet_key)
        ct = bytearray(cipher.encrypt(b"payload"))
        # Flip a byte in the middle (MAC lives at the end, but
        # any flipped byte invalidates the MAC).
        ct[len(ct) // 2] ^= 0x01
        with pytest.raises(DecryptionError):
            cipher.decrypt(bytes(ct))

    def test_malformed_key_raises(self) -> None:
        with pytest.raises(CipherError):
            FernetCipher("not-a-real-fernet-key")

    def test_empty_key_raises(self) -> None:
        with pytest.raises(CipherError):
            FernetCipher("")

    def test_bytes_key_accepted(self, fernet_key: str) -> None:
        # Passing the raw bytes form of the key should work the
        # same as passing the ascii-str form.
        cipher = FernetCipher(fernet_key.encode("ascii"))
        assert cipher.decrypt(cipher.encrypt(b"x")) == b"x"

    def test_encrypt_rejects_non_bytes(self, fernet_key: str) -> None:
        cipher = FernetCipher(fernet_key)
        with pytest.raises(CipherError):
            cipher.encrypt("string-not-bytes")  # type: ignore[arg-type]

    def test_decrypt_rejects_non_bytes(self, fernet_key: str) -> None:
        cipher = FernetCipher(fernet_key)
        with pytest.raises(DecryptionError):
            cipher.decrypt("not-bytes")  # type: ignore[arg-type]


class _NoReadAllStream:
    def __init__(self, payload: bytes) -> None:
        import io

        self._inner = io.BytesIO(payload)

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            raise AssertionError("whole-stream read is forbidden")
        return self._inner.read(size)


class TestChunkedAesGcmCipher:
    def test_stream_round_trip_never_reads_the_whole_source(self, fernet_key: str) -> None:
        import io

        payload = b"large-payload-" * 100_000
        cipher = ChunkedAesGcmCipher(
            fernet_key,
            chunk_bytes=64 * 1024,
            legacy_cipher=FernetCipher(fernet_key),
        )
        ciphertext = io.BytesIO()
        assert cipher.encrypt_stream(
            _NoReadAllStream(payload),
            ciphertext,
            associated_data=b"files/project/file.bin",
        ) == len(payload)
        ciphertext.seek(0)
        plaintext = io.BytesIO()
        assert cipher.decrypt_stream(
            ciphertext,
            plaintext,
            associated_data=b"files/project/file.bin",
        ) == len(payload)
        assert plaintext.getvalue() == payload

    def test_reads_existing_fernet_ciphertext(self, fernet_key: str) -> None:
        legacy = FernetCipher(fernet_key)
        cipher = ChunkedAesGcmCipher(fernet_key, legacy_cipher=legacy)
        assert cipher.decrypt(legacy.encrypt(b"legacy blob")) == b"legacy blob"

    def test_tamper_truncation_and_wrong_object_key_fail_closed(self, fernet_key: str) -> None:
        import io

        cipher = ChunkedAesGcmCipher(fernet_key, chunk_bytes=8)
        ciphertext = cipher.encrypt(b"authenticated payload")
        tampered = bytearray(ciphertext)
        tampered[-1] ^= 1
        with pytest.raises(DecryptionError):
            cipher.decrypt(bytes(tampered))
        with pytest.raises(DecryptionError):
            cipher.decrypt(ciphertext[:-1])

        bound = io.BytesIO()
        cipher.encrypt_stream(
            io.BytesIO(b"bound"),
            bound,
            associated_data=b"files/a",
        )
        bound.seek(0)
        with pytest.raises(DecryptionError):
            cipher.decrypt_stream(
                bound,
                io.BytesIO(),
                associated_data=b"files/b",
            )


class TestEncryptingBackend:
    def _wrap(self, tmp_path: Path, key: str) -> EncryptingBackend:
        inner = LocalFilesystemBackend(tmp_path, signing_secret="sentinel-signing")
        return EncryptingBackend(inner, FernetCipher(key))

    def test_put_writes_ciphertext_to_inner(self, tmp_path: Path, fernet_key: str) -> None:
        # Confirms the on-disk bytes are ciphertext, not
        # plaintext — the whole point of at-rest encryption.
        inner = LocalFilesystemBackend(tmp_path)
        backend = EncryptingBackend(inner, FernetCipher(fernet_key))
        backend.put("k", b"canary-plaintext-should-not-hit-disk")
        # Read the file directly via the inner backend.
        on_disk = inner.get("k")
        assert b"canary-plaintext-should-not-hit-disk" not in on_disk

    def test_get_round_trip(self, tmp_path: Path, fernet_key: str) -> None:
        backend = self._wrap(tmp_path, fernet_key)
        backend.put("k", b"the payload")
        assert backend.get("k") == b"the payload"

    def test_stored_object_size_is_plaintext(self, tmp_path: Path, fernet_key: str) -> None:
        # Fernet ciphertext is ~73 bytes larger than plaintext;
        # callers care about the plaintext length (that's the
        # "real" size of their data) so :meth:`put` reports the
        # input length.
        backend = self._wrap(tmp_path, fernet_key)
        payload = b"x" * 100
        result = backend.put("k", payload)
        assert result.size == 100

    def test_decrypt_fail_raises_object_storage_error(
        self, tmp_path: Path, fernet_key: str
    ) -> None:
        # Write ciphertext with key A, then try to read with key B.
        # Must surface as ObjectStorageError, NOT ObjectNotFoundError
        # — a rotated-key scenario should fail loudly, not look
        # like data loss.
        backend_a = self._wrap(tmp_path, fernet_key)
        backend_a.put("k", b"under-key-a")

        different_key = Fernet.generate_key().decode("ascii")
        backend_b = self._wrap(tmp_path, different_key)
        with pytest.raises(ObjectStorageError):
            backend_b.get("k")

    def test_missing_key_still_raises_object_not_found(
        self, tmp_path: Path, fernet_key: str
    ) -> None:
        backend = self._wrap(tmp_path, fernet_key)
        with pytest.raises(ObjectNotFoundError):
            backend.get("nope")

    def test_delete_and_exists_delegate(self, tmp_path: Path, fernet_key: str) -> None:
        backend = self._wrap(tmp_path, fernet_key)
        backend.put("k", b"data")
        assert backend.exists("k") is True
        backend.delete("k")
        assert backend.exists("k") is False

    def test_list_delegates(self, tmp_path: Path, fernet_key: str) -> None:
        backend = self._wrap(tmp_path, fernet_key)
        backend.put("folder/a", b"1")
        backend.put("folder/b", b"2")
        assert sorted(backend.list()) == ["folder/a", "folder/b"]

    def test_signed_url_raises_when_encryption_active(
        self, tmp_path: Path, fernet_key: str
    ) -> None:
        # Returning a URL that serves ciphertext would be worse
        # than a clean error — the holder would see unreadable
        # bytes with no indication of what went wrong. Fail
        # loudly so callers can choose whether to read through
        # the api's get() path or disable encryption.
        backend = self._wrap(tmp_path, fernet_key)
        backend.put("k", b"x")
        with pytest.raises(ObjectStorageError, match="encryption"):
            backend.generate_download_url("k", expires_in_seconds=60)

    def test_health_check_exercises_full_round_trip(self, tmp_path: Path, fernet_key: str) -> None:
        backend = self._wrap(tmp_path, fernet_key)
        h = backend.health_check()
        assert h.writable is True
        assert h.error is None
        assert h.backend_type.endswith("+encrypted")
        # Probe cleaned up.
        assert "_health_probe_enc" not in list(backend.list())

    def test_stream_put(self, tmp_path: Path, fernet_key: str) -> None:
        import io

        backend = self._wrap(tmp_path, fernet_key)
        backend.put("k", io.BytesIO(b"stream-payload"))
        assert backend.get("k") == b"stream-payload"

    def test_wrapper_rejects_none_inner(self, fernet_key: str) -> None:
        with pytest.raises(ObjectStorageError):
            EncryptingBackend(None, FernetCipher(fernet_key))  # type: ignore[arg-type]

    def test_wrapper_rejects_none_cipher(self, tmp_path: Path) -> None:
        inner = LocalFilesystemBackend(tmp_path)
        with pytest.raises(ObjectStorageError):
            EncryptingBackend(inner, None)  # type: ignore[arg-type]


class TestFactoryEncryptionWiring:
    def test_factory_wraps_when_key_set(self, tmp_path: Path, fernet_key: str) -> None:
        from backend.config import Settings

        cfg = Settings(
            object_storage_backend="local",
            object_storage_local_root=str(tmp_path),
            object_storage_encryption_key=fernet_key,
        )
        backend = get_object_storage(cfg)
        assert isinstance(backend, EncryptingBackend)
        from backend.modules.object_storage.metering import MeteredStorageBackend

        assert isinstance(backend.inner, MeteredStorageBackend)
        assert isinstance(backend.inner.inner._inner, LocalFilesystemBackend)

    def test_factory_writes_aes_envelopes_and_reads_legacy_fernet(
        self, tmp_path: Path, fernet_key: str
    ) -> None:
        import io

        from backend.config import Settings

        inner = LocalFilesystemBackend(tmp_path)
        inner.put("legacy", FernetCipher(fernet_key).encrypt(b"old bytes"))
        cfg = Settings(
            object_storage_backend="local",
            object_storage_local_root=str(tmp_path),
            object_storage_encryption_key=fernet_key,
        )
        backend = get_object_storage(cfg)

        assert backend.get("legacy") == b"old bytes"
        backend.put("new", _NoReadAllStream(b"new streaming bytes"))
        assert inner.get("new").startswith(b"LDGAES01")
        destination = io.BytesIO()
        assert backend.download_to("new", destination) == len(b"new streaming bytes")
        assert destination.getvalue() == b"new streaming bytes"

    def test_chunked_download_does_not_stage_ciphertext_on_disk(
        self, tmp_path: Path, fernet_key: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import io

        from backend.config import Settings

        cfg = Settings(
            object_storage_backend="local",
            object_storage_local_root=str(tmp_path),
            object_storage_encryption_key=fernet_key,
        )
        backend = get_object_storage(cfg)
        payload = b"bounded-stream-" * 100_000
        backend.put("large", io.BytesIO(payload))

        def reject_spooled_file(*_args, **_kwargs):
            raise AssertionError("download staged ciphertext in a temporary file")

        monkeypatch.setattr(
            "backend.modules.object_storage.encrypted.tempfile.SpooledTemporaryFile",
            reject_spooled_file,
        )
        destination = io.BytesIO()
        assert backend.download_to("large", destination) == len(payload)
        assert destination.getvalue() == payload

    def test_factory_leaves_unwrapped_when_key_empty(self, tmp_path: Path) -> None:
        from backend.config import Settings

        cfg = Settings(
            object_storage_backend="local",
            object_storage_local_root=str(tmp_path),
            object_storage_encryption_key="",
        )
        backend = get_object_storage(cfg)
        assert not isinstance(backend, EncryptingBackend)
        from backend.modules.object_storage.metering import MeteredStorageBackend

        assert isinstance(backend, MeteredStorageBackend)
        assert isinstance(backend.inner._inner, LocalFilesystemBackend)


def test_encrypted_download_preserves_tenant_and_storage_lease(tmp_path, fernet_key):
    import io
    from uuid import uuid4

    from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
    from backend.modules.metering.request_lease import current_lease, detach_lease, open_lease

    inner = LocalFilesystemBackend(tmp_path)
    backend = EncryptingBackend(inner, FernetCipher(fernet_key))
    backend.put("file", b"content")
    original = inner.download_to
    seen = []

    def record_context(key, destination):
        seen.append((get_tenant_id(), current_lease()))
        return original(key, destination)

    inner.download_to = record_context
    tenant_id = uuid4()
    token = open_lease()
    lease = current_lease()
    try:
        with tenant_scope(tenant_id):
            destination = io.BytesIO()
            assert backend.download_to("file", destination) == 7
            assert destination.getvalue() == b"content"
        assert seen == [(tenant_id, lease)]
    finally:
        assert detach_lease(token) is lease
    assert current_lease() is None
