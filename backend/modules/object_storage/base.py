"""Protocol + shared primitives for object-storage backends.

Kept backend-agnostic: no cloud SDK imports here, no filesystem
handling. Subclasses in ``local.py`` and ``s3.py`` own their
provider-specific logic.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Iterator, Optional, Union

if TYPE_CHECKING:
    from backend.modules.object_storage.range_reader import RangeReader


class ObjectStorageError(Exception):
    """Base error for object-storage failures."""


class ObjectNotFoundError(ObjectStorageError):
    """Raised when :meth:`ObjectStorageBackend.get` targets a key
    that doesn't exist. Separate from ``ObjectStorageError`` so
    callers can catch "missing key" as a distinct recoverable
    case (e.g., surface 404 to an HTTP client) rather than
    treating it the same as an S3 5xx."""


class InvalidObjectKeyError(ObjectStorageError, ValueError):
    """Raised by :func:`validate_object_key` when a key would be
    unsafe for the underlying backend. Subclasses both the
    object-storage error hierarchy + ``ValueError`` so callers
    using ``except ValueError`` on user input get a clean
    handoff."""


# Max logical key length. S3 allows 1024 bytes; local filesystems
# depend on PATH_MAX (often 4096). Cap at the stricter of the two
# so a key that round-trips one backend works on the other.
_MAX_KEY_LENGTH = 1024


def validate_object_key(key: str) -> None:
    """Reject keys that would be unsafe to pass to a backend.

    Enforced invariants:

    - Non-empty, reasonable length.
    - No leading ``/`` (keys are logical; leading slash in local
      FS would escape the configured root).
    - No ``..`` segments (path traversal).
    - No backslash (Windows path separator; local FS would
      interpret it).
    - No NUL / CR / LF (filesystem path injection + URL encoder
      confusion).

    The check is cheap + side-effect-free so backends call it at
    the top of every write / read / delete. Fail fast with a
    typed exception rather than quietly normalizing — silent
    normalization is how path-traversal bugs reappear years later.
    """
    if not isinstance(key, str):
        raise InvalidObjectKeyError(f"object key must be str; got {type(key).__name__}")
    if not key:
        raise InvalidObjectKeyError("object key must not be empty")
    if len(key) > _MAX_KEY_LENGTH:
        raise InvalidObjectKeyError(f"object key length {len(key)} exceeds max {_MAX_KEY_LENGTH}")
    if key.startswith("/"):
        raise InvalidObjectKeyError(f"object key must not start with '/': {key!r}")
    if "\\" in key:
        raise InvalidObjectKeyError(f"object key must not contain backslash: {key!r}")
    for forbidden in ("\x00", "\r", "\n"):
        if forbidden in key:
            raise InvalidObjectKeyError(
                f"object key must not contain control char {forbidden!r}: {key!r}"
            )
    # Segment-level ``..`` check catches both ``../foo`` and
    # ``foo/../bar``. Trailing slash is allowed on some providers
    # as a directory marker but makes keys ambiguous — reject so
    # the logical key space is a flat set.
    if key.endswith("/"):
        raise InvalidObjectKeyError(f"object key must not end with '/': {key!r}")
    for segment in key.split("/"):
        if segment == "..":
            raise InvalidObjectKeyError(f"object key must not contain '..' segment: {key!r}")
        if segment == "":
            # Catches ``foo//bar`` which would collapse to
            # ``foo/bar`` on some providers and stay distinct on
            # others — reject to keep key space unambiguous.
            raise InvalidObjectKeyError(f"object key must not contain empty segment: {key!r}")


def validate_byte_range(offset: int, length: int) -> None:
    """A range is a nonempty span addressed by a nonnegative byte offset."""
    if type(offset) is not int or type(length) is not int or offset < 0 or length < 1:
        raise ValueError("Object byte ranges require a nonnegative offset and positive length")


@dataclass(frozen=True)
class StoredObject:
    """Minimal metadata returned by :meth:`ObjectStorageBackend.put`.

    ``size`` is the byte count of the stored object after write;
    ``content_type`` is preserved on backends that record it (S3
    records it as an object metadata header; local FS does not and
    returns ``None``).
    """

    key: str
    size: int
    content_type: Optional[str]


@dataclass(frozen=True)
class ObjectStorageHealth:
    """Health probe result for an :class:`ObjectStorageBackend`.

    ``backend_type`` is the concrete backend name (``"local"`` /
    ``"s3"``) so the admin dashboard can render a per-backend
    tile. ``writable`` means the probe round-tripped a put + get
    + delete against a transient key; ``error`` carries a short
    diagnostic when the probe failed (full error strings are
    truncated at the health endpoint to avoid leaking cloud
    credentials into admin UI output)."""

    backend_type: str
    writable: bool
    error: Optional[str] = None


@dataclass(frozen=True)
class StorageUsage:
    """Aggregate byte + object-count footprint of an
    :class:`ObjectStorageBackend`.

    Reports what's actually stored at the backend layer — for
    the encrypted wrapper this is ciphertext size (what the
    disk / bucket actually holds), not plaintext size, since
    operator capacity planning + billing care about storage
    consumed, not logical data volume.

    ``reserved_keys_excluded`` is the count of internal-only
    keys (health probes, in-flight temp files) filtered from
    the report so operators see user-visible usage only.

    ``truncated`` is set when the backend's usage walk hit its
    per-call object ceiling — the reported totals are a
    lower bound. Admin UIs should render a "(truncated)"
    indicator so operators know the number under-counts.
    """

    backend_type: str
    total_bytes: int
    object_count: int
    reserved_keys_excluded: int = 0
    truncated: bool = False


# Reserved internal-only keys used by backend health / metering.
# Declared here so both :class:`LocalFilesystemBackend` and
# :class:`S3Backend` agree on what's "internal" — drifting the
# probe key in one place without updating the skip set in the
# other would cause leftover probes to show up in ``usage()`` /
# ``list()`` output.
HEALTH_PROBE_KEY_LOCAL = ".health_probe"
HEALTH_PROBE_KEY_S3 = "_health_probe"
HEALTH_PROBE_KEY_AZURE = "_health_probe"


class ObjectStorageBackend(ABC):
    """Abstract base class for object-storage backends.

    Callers depend on this type, never on a concrete backend, so
    swapping backends is a settings change. Backends must raise
    :class:`InvalidObjectKeyError` on unsafe keys (via
    :func:`validate_object_key`) and :class:`ObjectNotFoundError`
    on missing-key reads.
    """

    @abstractmethod
    def put(
        self,
        key: str,
        data: Union[bytes, IO[bytes]],
        *,
        content_type: Optional[str] = None,
    ) -> StoredObject:
        """Write ``data`` at ``key`` (overwriting any existing
        value). ``data`` may be bytes or a readable binary
        stream. First-party filesystem and cloud backends consume
        streams incrementally."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Read the object at ``key`` as bytes. Raises
        :class:`ObjectNotFoundError` when the key doesn't exist."""

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        """Stream ``key`` into ``destination`` and return bytes written.

        The default preserves compatibility for third-party/test backends.
        Cloud and filesystem backends override it to avoid whole-blob buffering.
        """
        payload = self.get(key)
        destination.write(payload)
        return len(payload)

    def range_reader(self, key: str) -> RangeReader:
        """Create a bounded logical reader; transfer counts are physical bytes."""
        from backend.modules.object_storage.range_reader import PlainRangeReader

        return PlainRangeReader(self, key)

    def download_range_to(
        self, key: str, destination: IO[bytes], *, offset: int, length: int
    ) -> int:
        """Stream exactly one byte range, or report unsupported before reading.

        Encrypted and third-party backends keep their whole-object reader;
        callers may explicitly fall back without bypassing those wrappers.
        """
        validate_object_key(key)
        validate_byte_range(offset, length)
        raise NotImplementedError("This object backend does not support byte-range reads")

    @abstractmethod
    def stored_size(self, key: str) -> int:
        """Return the backend-stored byte size for ``key``.

        This is the physical size used for capacity checks. Wrappers
        that transform bytes at rest (encryption) should delegate to
        the inner backend so the returned value matches storage
        consumed, not necessarily plaintext bytes.
        """

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove ``key``. Idempotent — missing key is a no-op."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Return ``True`` if the key exists, ``False`` otherwise."""

    @abstractmethod
    def usage(self, *, complete: bool = False) -> StorageUsage:
        """Sum up storage consumption across every non-reserved
        key. Called by the admin usage tile.

        Display reads (the default) may stop at a backend's object cap
        and report ``truncated``. ``complete=True`` is for authoritative
        readers (the storage sampler and capacity admission): the walk
        covers every object, and ``truncated`` then means only that the
        listing failed partway.

        Reserved internal keys (health probes, temp files) are
        excluded from ``total_bytes`` / ``object_count`` and
        counted separately on ``reserved_keys_excluded``.
        Implementations MUST NOT raise for user-facing errors
        (missing credentials, bucket not found) — those should
        return an explicit error path at a higher layer rather
        than breaking the tile."""

    def usage_for_prefix(self, prefix: str, *, complete: bool = False) -> StorageUsage:
        """Read physical bytes for a scoped prefix; native backends use listing metadata.

        ``complete`` has the meaning described on :meth:`usage`; this walk
        is never capped.
        """
        total = count = 0
        for key in self.list(prefix):
            total += self.stored_size(key)
            count += 1
        return StorageUsage(backend_type=type(self).__name__, total_bytes=total, object_count=count)

    @abstractmethod
    def health_check(self) -> ObjectStorageHealth:
        """Probe whether the backend is reachable + writable.

        Admin surface consumer. Must be side-effect-safe — a
        transient probe key that's always cleaned up, no user
        data touched. Any exception must be caught and surfaced
        via ``ObjectStorageHealth.error``; this method never
        raises."""

    @abstractmethod
    def generate_download_url(self, key: str, *, expires_in_seconds: int = 300) -> str:
        """Return a time-limited URL that lets the holder GET the
        object at ``key`` without further authentication.

        S3 returns a presigned URL pointing at the bucket. Local
        backend returns a relative URL like
        ``/api/objects/{token}`` where the token is an HMAC-
        signed capability verified by a dedicated endpoint.
        Callers should treat the return value opaquely and NOT
        parse/modify it.

        ``expires_in_seconds`` must be positive; implementations
        may clamp it to a provider-specific ceiling (S3: 7 days;
        local: configurable via settings). Raises
        :class:`InvalidObjectKeyError` if the key is unsafe."""

    @abstractmethod
    def list(self, prefix: str = "") -> Iterator[str]:
        """Yield every key starting with ``prefix``. Order is
        backend-dependent — callers should not assume any sort.
        Empty prefix lists everything under the backend root."""
