"""Local-filesystem backend.

Stores objects under a configurable root directory, one file per
key. Suitable for dev / small self-hosted deployments where the
operator doesn't want to run an S3-compatible service. Scales to
the filesystem's inode + pathlength limits; large deployments
should use :class:`S3Backend`.

Safety: every key is validated via :func:`validate_object_key`
before touching disk, AND the resolved path is checked to be
within the backend's root using :meth:`Path.resolve` + a
startswith-check. Two layers because key validation rejects
unsafe keys at parse time and the resolve-check catches anything
the validator missed (symlink traversal via a link the operator
placed inside the root, for example).
"""

from __future__ import annotations

import io
import os
import shutil
import tempfile
from pathlib import Path
from typing import IO, Iterator, Optional, Union

from backend.modules.object_storage.base import (
    HEALTH_PROBE_KEY_LOCAL,
    InvalidObjectKeyError,
    ObjectNotFoundError,
    ObjectStorageBackend,
    ObjectStorageError,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
    validate_byte_range,
    validate_object_key,
)
from backend.modules.object_storage.signing import make_download_token

# Aliased to keep the narrow in-module name. Sourced from
# :mod:`backend.modules.object_storage.base` so the list-skip
# filter, the health_check probe, and the usage filter can't drift
# apart.
_PROBE_KEY = HEALTH_PROBE_KEY_LOCAL


class LocalFilesystemBackend(ObjectStorageBackend):
    """File-per-key object storage under a root directory.

    The root is created on first write if it doesn't exist;
    subsequent puts create intermediate directories as needed.
    """

    def __init__(
        self,
        root: Union[str, Path],
        *,
        signing_secret: Optional[str] = None,
        download_url_base: str = "/api/objects",
    ) -> None:
        self._root = Path(root).expanduser().resolve()
        # Secret used by :meth:`generate_download_url` to sign
        # tokens the ``/api/objects/{token}`` endpoint verifies.
        # ``None`` disables signed URL generation — useful for
        # tests that don't exercise the HTTP surface.
        self._signing_secret = signing_secret
        self._download_url_base = download_url_base.rstrip("/")

    @property
    def root(self) -> Path:
        """Resolved absolute root directory. Read-only — reassigning
        the root at runtime would change which keys resolve where
        and is always a bug."""
        return self._root

    def _resolve(self, key: str) -> Path:
        """Validate + resolve a logical key to an absolute path,
        asserting the result stays within :attr:`root`."""
        validate_object_key(key)
        target = (self._root / key).resolve()
        # ``Path.resolve`` normalizes ``..`` and follows symlinks;
        # after resolution the result MUST still be under root.
        # This catches attacks via symlinks the operator placed
        # inside the root (which the key validator can't see
        # because it only inspects the string).
        try:
            target.relative_to(self._root)
        except ValueError as e:
            raise InvalidObjectKeyError(
                f"object key {key!r} resolved outside the backend root"
            ) from e
        return target

    def put(
        self,
        key: str,
        data: Union[bytes, IO[bytes]],
        *,
        content_type: Optional[str] = None,
    ) -> StoredObject:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Write to a unique temp file + atomic rename so a
        # concurrent reader never sees a half-written object AND
        # concurrent writers to the same key never clobber each
        # other's in-flight partial. ``NamedTemporaryFile`` gives
        # us a random suffix that's unique per call. The temp
        # lives in the same parent dir so ``os.replace`` is on the
        # same filesystem — cross-filesystem rename would fall
        # back to copy+delete and lose atomicity.
        buf = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
        size = 0
        with tempfile.NamedTemporaryFile(
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".partial",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            try:
                while True:
                    chunk = buf.read(64 * 1024)
                    if not chunk:
                        break
                    tmp.write(chunk)
                    size += len(chunk)
            except BaseException:
                # Clean up the orphan before re-raising so a
                # failed put doesn't litter the root.
                tmp.close()
                tmp_path.unlink(missing_ok=True)
                raise
        os.replace(tmp_path, target)
        # content_type isn't persisted (local FS has no
        # first-class metadata slot) — we still echo it in the
        # returned StoredObject so callers that pass a known type
        # get symmetric behavior across backends.
        return StoredObject(key=key, size=size, content_type=content_type)

    def get(self, key: str) -> bytes:
        target = self._resolve(key)
        try:
            with open(target, "rb") as src:
                return src.read()
        except FileNotFoundError as e:
            raise ObjectNotFoundError(f"key not found: {key!r}") from e

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        target = self._resolve(key)
        try:
            with open(target, "rb") as source:
                shutil.copyfileobj(source, destination, length=1024 * 1024)
            return target.stat().st_size
        except FileNotFoundError as exc:
            raise ObjectNotFoundError(f"key not found: {key!r}") from exc

    def download_range_to(
        self, key: str, destination: IO[bytes], *, offset: int, length: int
    ) -> int:
        validate_byte_range(offset, length)
        target = self._resolve(key)
        try:
            with open(target, "rb") as source:
                source.seek(offset)
                remaining = length
                while remaining:
                    chunk = source.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ObjectStorageError("Object ended before the requested byte range")
                    destination.write(chunk)
                    remaining -= len(chunk)
            return length
        except FileNotFoundError as exc:
            raise ObjectNotFoundError(f"key not found: {key!r}") from exc

    def stored_size(self, key: str) -> int:
        target = self._resolve(key)
        try:
            return target.stat().st_size
        except FileNotFoundError as e:
            raise ObjectNotFoundError(f"key not found: {key!r}") from e

    def delete(self, key: str) -> None:
        target = self._resolve(key)
        try:
            target.unlink()
        except FileNotFoundError:
            # Idempotent — missing key is a no-op, matching the
            # contract spec. S3 DELETE also returns 204 for
            # non-existent keys, so cross-backend behavior is
            # aligned.
            pass

    def exists(self, key: str) -> bool:
        target = self._resolve(key)
        return target.is_file()

    def list(self, prefix: str = "") -> Iterator[str]:
        # Empty prefix lists all files under root. Validate only
        # non-empty prefixes to keep "list everything" as a
        # legitimate use — but even the non-empty validation
        # tolerates a trailing ``/`` on the prefix (unlike keys
        # proper) since that's a natural "dir listing" idiom.
        if prefix:
            clean_prefix = prefix.rstrip("/")
            if clean_prefix:
                validate_object_key(clean_prefix)
        # A prefix can end partway through a filename or namespace, as with
        # S3/Azure listings. Start at its parent and filter complete keys.
        base = self._root / prefix if prefix.endswith("/") else (self._root / prefix).parent
        if not prefix:
            base = self._root
        if not base.exists():
            return
        # Symlink-safe: resolve the base + confirm it's still
        # under root before walking. An operator-placed symlink
        # inside root pointing outside is otherwise followed by
        # ``rglob`` and leaks external paths through ``list()``.
        resolved_base = base.resolve()
        try:
            resolved_base.relative_to(self._root)
        except ValueError:
            return
        for path in resolved_base.rglob("*"):
            if not path.is_file():
                continue
            # Per-entry guard catches symlinks inside a nested
            # subtree that were dereferenced by rglob (``resolve``
            # on the entry points outside root even though the
            # parent dir resolved clean).
            try:
                resolved_path = path.resolve()
                resolved_path.relative_to(self._root)
            except ValueError:
                continue
            if path.name.startswith(".") and ".partial" in path.name:
                # Skip in-flight temp files from interrupted puts.
                # The tempfile.NamedTemporaryFile form is
                # ``.{name}.{random}.partial`` — substring check
                # matches both shapes.
                continue
            if path.name == _PROBE_KEY:
                # Reserved internal health-probe key — hidden from
                # callers so a crashed probe (process kill between
                # put + delete) doesn't leak a ghost entry into
                # every subsequent list() result.
                continue
            key = str(path.relative_to(self._root)).replace(os.sep, "/")
            if key.startswith(prefix):
                yield key

    def generate_download_url(
        self,
        key: str,
        *,
        expires_in_seconds: int = 300,
    ) -> str:
        """Return a relative URL like ``{base}/{token}`` that the
        ``GET /api/objects/{token}`` endpoint redeems to stream
        the object. The token is HMAC-signed over (key, exp) with
        the configured ``signing_secret`` so it's tamper-evident
        and time-limited.

        Raises :class:`ObjectStorageError` if no signing secret
        was configured — signed URLs require server-held secret."""
        validate_object_key(key)
        if expires_in_seconds <= 0:
            raise ValueError("expires_in_seconds must be positive")
        if not self._signing_secret:
            raise ObjectStorageError(
                "LocalFilesystemBackend has no signing_secret configured; "
                "set settings.object_storage_signing_key (or fallback "
                "secret_key) before generating signed URLs."
            )
        token = make_download_token(
            key,
            secret=self._signing_secret,
            expires_in_seconds=expires_in_seconds,
        )
        return f"{self._download_url_base}/{token}"

    def usage(self, *, complete: bool = False) -> StorageUsage:
        """Walk the root and sum file sizes. The walk is never capped,
        so ``complete`` changes nothing here. Skips reserved keys
        (``.health_probe`` + in-flight ``.partial`` temp files)
        so the report reflects user-visible storage."""
        if not self._root.exists():
            return StorageUsage(backend_type="local", total_bytes=0, object_count=0)
        total_bytes = 0
        count = 0
        reserved = 0
        incomplete = False
        try:
            for path in self._root.rglob("*"):
                if not path.is_file():
                    continue
                # Same skip rules as :meth:`list` so usage and
                # listing agree on what's user-visible.
                try:
                    resolved = path.resolve()
                    resolved.relative_to(self._root)
                except ValueError:
                    continue
                if path.name.startswith(".") and ".partial" in path.name:
                    reserved += 1
                    continue
                if path.name == _PROBE_KEY:
                    reserved += 1
                    continue
                try:
                    total_bytes += path.stat().st_size
                    count += 1
                except FileNotFoundError:
                    # File disappeared mid-walk — common when
                    # there's concurrent writer churn. Skip.
                    continue
                except OSError:
                    incomplete = True
        except OSError:
            # Unreadable directory somewhere in the tree; return
            # what we've summed so far rather than failing the tile.
            incomplete = True
        return StorageUsage(
            backend_type="local",
            total_bytes=total_bytes,
            object_count=count,
            reserved_keys_excluded=reserved,
            truncated=incomplete,
        )

    def health_check(self) -> ObjectStorageHealth:
        """Verify the root directory exists and is writable via a
        probe put + get + delete at the reserved ``_PROBE_KEY``.
        Errors surface as strings on :class:`ObjectStorageHealth`;
        this method never raises."""
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            self.put(_PROBE_KEY, b"ok")
            if self.get(_PROBE_KEY) != b"ok":
                return ObjectStorageHealth(
                    backend_type="local",
                    writable=False,
                    error="probe round-trip did not return expected bytes",
                )
            self.delete(_PROBE_KEY)
            return ObjectStorageHealth(backend_type="local", writable=True)
        except Exception as e:
            # Best-effort cleanup — probe may have landed partway.
            try:
                self.delete(_PROBE_KEY)
            except Exception:
                pass
            return ObjectStorageHealth(
                backend_type="local",
                writable=False,
                error=str(e)[:200],
            )
