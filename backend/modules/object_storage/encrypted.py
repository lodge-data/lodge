"""Streaming authenticated at-rest encryption for object storage.

Wraps an inner backend (local FS, S3, etc.) and encrypts every
``put`` + decrypts every ``get`` using a :class:`Cipher`. All
other operations (``delete``, ``exists``, ``list``,
``generate_download_url``, ``health_check``) delegate unchanged
to the inner backend.

Design notes:

- **Client-side encryption**: ciphertext lives in the inner
  backend. An operator or attacker with filesystem / bucket
  access sees only authenticated ciphertext. The decryption
  key lives in the api process config — a leak of the inner
  backend's storage alone doesn't compromise plaintext.
- **Signed download URLs are broken by this wrapper**: the
  downstream URL serves raw bytes (which would be ciphertext
  for S3 presigned, or ciphertext through ``/api/objects``
  for local). We intentionally let the call reach the inner
  backend's generator, but produce a ciphertext URL that's
  only useful to a holder of the decryption key. Server-side
  transparent decryption on the local verify endpoint can be
  added when needed; S3 presigned URLs are more involved.
- **Bounded memory and disk**: chunked encryption streams through a bounded pipe
  into the provider uploader. Reads likewise pipe provider bytes through the
  decryptor. Neither direction needs a temporary copy of the complete blob.
"""

from __future__ import annotations

import io
import os
import tempfile
import threading
from contextvars import copy_context
from typing import IO, TYPE_CHECKING, Iterator, Optional, Union, cast

if TYPE_CHECKING:
    from backend.modules.object_storage.range_reader import RangeReader

from backend.modules.object_storage.base import (
    ObjectNotFoundError,
    ObjectStorageBackend,
    ObjectStorageError,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
)
from backend.modules.object_storage.cipher import ChunkedAesGcmCipher, Cipher, DecryptionError
from backend.modules.object_storage.streaming import SizedStream, remaining_stream_size


class EncryptingBackend(ObjectStorageBackend):
    """Decorator backend that encrypts on put + decrypts on get."""

    def __init__(self, inner: ObjectStorageBackend, cipher: Cipher) -> None:
        if inner is None:
            raise ObjectStorageError("EncryptingBackend requires an inner backend")
        if cipher is None:
            raise ObjectStorageError("EncryptingBackend requires a cipher")
        self._inner = inner
        self._cipher = cipher
        # Cache the inner type label at construction so
        # ``health_check`` doesn't probe the inner backend four
        # times per call to resolve its name. Using the class
        # name is good enough for the admin tile; operators who
        # want the richer label can inspect ``inner.health_check()``
        # directly. This also avoids unbounded recursion if
        # ``EncryptingBackend`` ever wraps another encrypted
        # instance — the probe cascade would otherwise re-enter
        # the outer backend via the inner's health_check.
        self._inner_label = type(inner).__name__

    @property
    def inner(self) -> ObjectStorageBackend:
        """Read-only pointer to the wrapped backend. Exposed so
        health / diagnostic code can identify the storage side
        separately from the encryption side."""
        return self._inner

    def put(
        self,
        key: str,
        data: Union[bytes, IO[bytes]],
        *,
        content_type: Optional[str] = None,
    ) -> StoredObject:
        source = io.BytesIO(bytes(data)) if isinstance(data, (bytes, bytearray)) else data
        if isinstance(self._cipher, ChunkedAesGcmCipher):
            return self._put_stream(key, source, content_type=content_type)
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as ciphertext:
            plaintext_size = self._cipher.encrypt_stream(
                source,
                ciphertext,
                associated_data=key.encode("utf-8"),
            )
            ciphertext.seek(0)
            result = self._inner.put(key, ciphertext, content_type=content_type)
        return StoredObject(key=result.key, size=plaintext_size, content_type=result.content_type)

    def _put_stream(self, key: str, source: IO[bytes], *, content_type: str | None) -> StoredObject:
        size = remaining_stream_size(source)
        cipher = self._cipher
        assert isinstance(cipher, ChunkedAesGcmCipher)
        read_fd, write_fd = os.pipe()
        ciphertext = os.fdopen(read_fd, "rb")
        writer = os.fdopen(write_fd, "wb")
        encryption_errors: list[BaseException] = []
        plaintext_sizes: list[int] = []

        def encrypt() -> None:
            try:
                plaintext_sizes.append(
                    self._cipher.encrypt_stream(source, writer, associated_data=key.encode())
                )
            except BaseException as exc:
                encryption_errors.append(exc)
            finally:
                try:
                    writer.close()
                except BaseException as exc:
                    encryption_errors.append(exc)

        producer = threading.Thread(
            target=copy_context().run,
            args=(encrypt,),
            name="encrypted-object-upload",
            daemon=True,
        )
        upload_error = None
        result = None
        try:
            producer.start()
            payload = (
                SizedStream(ciphertext, cipher.encrypted_size(size))
                if size is not None
                else ciphertext
            )
            result = self._inner.put(key, cast(IO[bytes], payload), content_type=content_type)
        except BaseException as exc:
            upload_error = exc
        finally:
            ciphertext.close()
            if producer.ident is not None:
                producer.join()
            else:
                writer.close()
        if upload_error is not None and (
            not encryption_errors or isinstance(encryption_errors[0], BrokenPipeError)
        ):
            raise upload_error
        if encryption_errors:
            # The provider may have committed a short ciphertext stream before
            # its producer failed. Never leave that object available to readers.
            self._inner.delete(key)
            raise encryption_errors[0]
        assert result is not None
        return StoredObject(
            key=result.key, size=plaintext_sizes[0], content_type=result.content_type
        )

    def get(self, key: str) -> bytes:
        destination = io.BytesIO()
        self.download_to(key, destination)
        return destination.getvalue()

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        read_fd, write_fd = os.pipe()
        ciphertext = os.fdopen(read_fd, "rb", buffering=0)
        ciphertext_writer = os.fdopen(write_fd, "wb", buffering=0)
        source_errors: list[BaseException] = []

        def stream_ciphertext() -> None:
            try:
                self._inner.download_to(key, ciphertext_writer)
            except BaseException as exc:
                source_errors.append(exc)
            finally:
                ciphertext_writer.close()

        producer = threading.Thread(
            target=copy_context().run,
            args=(stream_ciphertext,),
            name="encrypted-object-download",
            daemon=True,
        )
        producer.start()
        plaintext_size = 0
        decryption_error: BaseException | None = None
        try:
            plaintext_size = self._cipher.decrypt_stream(
                ciphertext,
                destination,
                associated_data=key.encode("utf-8"),
            )
        except BaseException as exc:
            decryption_error = exc
        finally:
            ciphertext.close()
            producer.join()

        source_error = source_errors[0] if source_errors else None
        if source_error is not None and not (
            decryption_error is not None and isinstance(source_error, BrokenPipeError)
        ):
            raise source_error
        if isinstance(decryption_error, DecryptionError):
            # Object exists but can't be decoded. Re-raise as
            # ObjectStorageError with a distinct message so the
            # caller can distinguish "wrong key / tampered blob"
            # from "object not found". We intentionally do NOT
            # raise ObjectNotFoundError — that would hide the
            # key mismatch from operator logs and let a rotated
            # key silently look like data loss.
            raise ObjectStorageError(f"decryption failed for {key!r}") from decryption_error
        if decryption_error is not None:
            raise decryption_error
        return plaintext_size

    def range_reader(self, key: str) -> RangeReader:
        from backend.modules.object_storage.cipher import ChunkedAesGcmCipher
        from backend.modules.object_storage.cipher_ranges import AuthenticatedRangeReader

        if not isinstance(self._cipher, ChunkedAesGcmCipher):
            raise NotImplementedError("legacy encryption requires full decryption")
        return AuthenticatedRangeReader(self._inner.range_reader(key), self._cipher, key)

    def stored_size(self, key: str) -> int:
        return self._inner.stored_size(key)

    def delete(self, key: str) -> None:
        self._inner.delete(key)

    def exists(self, key: str) -> bool:
        return self._inner.exists(key)

    def list(self, prefix: str = "") -> Iterator[str]:
        return self._inner.list(prefix)

    def generate_download_url(
        self,
        key: str,
        *,
        expires_in_seconds: int = 300,
    ) -> str:
        # Fail loudly rather than silently returning a URL that
        # serves opaque ciphertext to the browser. A client that
        # fetched the URL would see authenticated encrypted bytes,
        # which is strictly worse than a clean error.
        # Transparent-decrypt-on-redeem is not yet wired: the
        # local verify endpoint would decrypt before streaming,
        # and S3 presigned URLs would need a stream-decrypt
        # proxy. Until then, callers must use ``get()`` through
        # the api layer.
        raise ObjectStorageError(
            "generate_download_url is not supported when at-rest "
            "encryption is active — the holder would receive "
            "ciphertext. Read via the api's get() path instead."
        )

    def usage_for_prefix(self, prefix: str, *, complete: bool = False) -> StorageUsage:
        return self._inner.usage_for_prefix(prefix, complete=complete)

    def usage(self, *, complete: bool = False) -> StorageUsage:
        """Delegate to the inner backend. Reports ciphertext-on-
        disk size, which IS what physically occupies storage —
        plaintext size is a logical quantity that doesn't match
        operator capacity planning or billing. The
        ``backend_type`` is annotated ``+encrypted`` so the admin
        tile reflects that the reported bytes include encryption overhead."""
        inner_usage = self._inner.usage(complete=complete)
        return StorageUsage(
            backend_type=f"{self._inner_label}+encrypted",
            total_bytes=inner_usage.total_bytes,
            object_count=inner_usage.object_count,
            reserved_keys_excluded=inner_usage.reserved_keys_excluded,
            truncated=inner_usage.truncated,
        )

    def health_check(self) -> ObjectStorageHealth:
        """Probe the full encrypt→inner-put→inner-get→decrypt
        round-trip so the health tile reflects real encryption
        correctness (a bad key or missing cipher would fail the
        probe here, not silently write undecryptable bytes)."""
        probe_key = "_health_probe_enc"
        label = f"{self._inner_label}+encrypted"
        try:
            self.put(probe_key, b"ok")
            if self.get(probe_key) != b"ok":
                self._safe_delete(probe_key)
                return ObjectStorageHealth(
                    backend_type=label,
                    writable=False,
                    error="encrypt/decrypt round-trip mismatch",
                )
            self._safe_delete(probe_key)
            return ObjectStorageHealth(backend_type=label, writable=True)
        except ObjectNotFoundError as e:
            # Inner get returned "missing" immediately after put —
            # an inner-backend bug (e.g. writes going to /dev/null).
            # Report explicitly so operators know encryption isn't
            # what's broken.
            self._safe_delete(probe_key)
            return ObjectStorageHealth(
                backend_type=label,
                writable=False,
                error=f"inner backend probe missed: {e}",
            )
        except Exception as e:
            self._safe_delete(probe_key)
            return ObjectStorageHealth(
                backend_type=label,
                writable=False,
                error=type(e).__name__,
            )

    # ------------------------------------------------------------------

    def _safe_delete(self, key: str) -> None:
        try:
            self._inner.delete(key)
        except Exception:
            # Health check must not raise — probe cleanup is
            # best-effort, and the next probe will overwrite.
            pass


__all__ = ["EncryptingBackend"]
