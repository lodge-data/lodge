"""Amazon S3 (and S3-compatible) backend.

Lazy-imports :mod:`boto3` so that a deployment that doesn't need
S3 doesn't have to install the SDK. Operators who flip
``object_storage_backend`` to ``"s3"`` without installing boto3
get a typed :class:`S3BackendUnavailableError` at construction
time with an actionable install hint — the api won't crash on
startup if S3 is configured but the dep is missing.

Compatible with MinIO / Ceph / DigitalOcean Spaces via the
``endpoint_url`` setting, so self-hosted S3-compatible stores
work without a code change.
"""

from __future__ import annotations

import io
import time
from typing import IO, TYPE_CHECKING, Iterator, Optional, Union

if TYPE_CHECKING:
    from backend.modules.asset_graph.runtime.deadline import GraphExecutionDeadline

from backend.modules.object_storage.base import (
    HEALTH_PROBE_KEY_S3,
    ObjectNotFoundError,
    ObjectStorageBackend,
    ObjectStorageError,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
    validate_byte_range,
    validate_object_key,
)


def active_graph_deadline() -> GraphExecutionDeadline | None:
    """Read the active asset-graph deadline, importing the helper on use.

    The helper is a contextvar read over three stdlib imports, but it lives
    under ``backend.modules.asset_graph``, whose package __init__ builds the
    whole graph runtime and reaches back into ``backend.modules.assets`` --
    which imports this package for object storage. Binding the name at module
    scope therefore made a storage backend the opening move of an import
    cycle, and building the scheduler registry in a fresh process died on it.
    Deferring to call time keeps the dependency and drops the cycle.
    """
    from backend.modules.asset_graph.runtime.deadline import (
        active_graph_deadline as read_deadline,
    )

    return read_deadline()


# Reserved keys that appear in listings but aren't user-visible.
# Built from the shared constant so ``health_check`` + ``usage``
# can't drift on what counts as "internal".
_S3_RESERVED_KEYS: frozenset[str] = frozenset({HEALTH_PROBE_KEY_S3})

# Hard cap on objects walked by ``usage()``. A bucket with
# millions of keys would otherwise block the request thread for
# tens of minutes while paginating. When the cap is hit, usage
# returns a truncated result so the admin UI can render a
# "N+ objects" indicator rather than a misleading exact count.
_USAGE_MAX_OBJECTS = 100_000
_USAGE_INTERACTIVE_MAX_SECONDS = 8.0


class S3BackendUnavailableError(ObjectStorageError):
    """Raised when :mod:`boto3` is not installed but the operator
    has configured the S3 backend. Separate from
    :class:`ObjectStorageError` so operators get a clean startup
    message rather than a buried ImportError."""


class S3Backend(ObjectStorageBackend):
    """S3 object-storage backend.

    Lazy boto3 import: construction fails fast with
    :class:`S3BackendUnavailableError` if the dep is missing.
    Callers that don't construct this class (the local-FS default
    path) never trigger the import.
    """

    def __init__(
        self,
        bucket: str,
        *,
        region: Optional[str] = None,
        endpoint_url: Optional[str] = None,
        access_key_id: Optional[str] = None,
        secret_access_key: Optional[str] = None,
    ) -> None:
        try:
            import boto3  # type: ignore[import-not-found]
            from botocore.config import Config  # type: ignore[import-not-found]
            from botocore.exceptions import ClientError  # type: ignore[import-not-found]
        except ImportError as e:
            raise S3BackendUnavailableError(
                "boto3 is required for the S3 object-storage backend. "
                "Install with `pip install boto3` or switch "
                "`object_storage_backend` back to 'local'."
            ) from e

        if not bucket:
            raise ObjectStorageError("S3 backend requires a non-empty bucket name")

        # Stash the exception class on self so :meth:`_client_error`
        # and call sites can reference it without re-importing.
        self._client_error_cls = ClientError
        self._bucket = bucket
        # Graph delivery runs in worker/API paths where an object provider must
        # have a finite connection/read/retry ceiling.  Without this config a
        # stalled multipart part can hold one bounded delivery slot forever.
        self._client = boto3.client(
            "s3",
            region_name=region or None,
            endpoint_url=endpoint_url or None,
            aws_access_key_id=access_key_id or None,
            aws_secret_access_key=secret_access_key or None,
            config=Config(
                connect_timeout=30,
                read_timeout=30,
                retries={"mode": "standard", "max_attempts": 3},
            ),
        )

    @property
    def bucket(self) -> str:
        return self._bucket

    def put(
        self,
        key: str,
        data: Union[bytes, IO[bytes]],
        *,
        content_type: Optional[str] = None,
    ) -> StoredObject:
        validate_object_key(key)
        # Compute size from the input rather than round-tripping
        # a follow-up head_object: the extra HTTP call races with
        # concurrent deletes (unhandled ClientError would bubble
        # out of put()) and doubles the per-write request count.
        # For bytes input size is exact; for stream input we
        # report -1 as "unknown" so callers that care can opt
        # into a measurement path (none today).
        if isinstance(data, (bytes, bytearray)):
            size = len(data)
            body: Union[IO[bytes], io.BytesIO] = io.BytesIO(bytes(data))
        else:
            body = data
            size = -1
        extra: dict[str, str] = {}
        if content_type:
            extra["ContentType"] = content_type
        # ``upload_fileobj`` streams; never loads the full body
        # into memory.
        self._client.upload_fileobj(Fileobj=body, Bucket=self._bucket, Key=key, ExtraArgs=extra)
        return StoredObject(key=key, size=size, content_type=content_type)

    def get(self, key: str) -> bytes:
        validate_object_key(key)
        deadline = active_graph_deadline()
        if deadline is not None:
            deadline.check()
        try:
            resp = self._client.get_object(Bucket=self._bucket, Key=key)
        except self._client_error_cls as e:
            # S3 returns ``NoSuchKey`` (404) for missing keys;
            # normalize to our typed exception so callers don't
            # have to know the S3 error code.
            if _is_not_found(e):
                raise ObjectNotFoundError(f"key not found: {key!r}") from e
            raise ObjectStorageError(f"S3 get_object failed for {key!r}") from e
        payload = resp["Body"].read()
        if deadline is not None:
            deadline.check()
        return payload

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        validate_object_key(key)
        deadline = active_graph_deadline()
        if deadline is not None:
            deadline.check()
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
        except self._client_error_cls as exc:
            if _is_not_found(exc):
                raise ObjectNotFoundError(f"key not found: {key!r}") from exc
            raise ObjectStorageError(f"S3 get_object failed for {key!r}") from exc
        total = 0
        for chunk in response["Body"].iter_chunks(chunk_size=1024 * 1024):
            if deadline is not None:
                deadline.check()
            if chunk:
                destination.write(chunk)
                total += len(chunk)
        if deadline is not None:
            deadline.check()
        return total

    def download_range_to(
        self, key: str, destination: IO[bytes], *, offset: int, length: int
    ) -> int:
        validate_object_key(key)
        validate_byte_range(offset, length)
        deadline = active_graph_deadline()
        if deadline is not None:
            deadline.check()
        try:
            response = self._client.get_object(
                Bucket=self._bucket, Key=key, Range=f"bytes={offset}-{offset + length - 1}"
            )
        except self._client_error_cls as exc:
            if _is_not_found(exc):
                raise ObjectNotFoundError(f"key not found: {key!r}") from exc
            raise ObjectStorageError(f"S3 range download failed for {key!r}") from exc
        body = response["Body"]
        try:
            if not str(response.get("ContentRange", "")).startswith(
                f"bytes {offset}-{offset + length - 1}/"
            ):
                raise ObjectStorageError("S3 did not honor the requested byte range")
            total = 0
            for chunk in body.iter_chunks(chunk_size=1024 * 1024):
                if deadline is not None:
                    deadline.check()
                if total + len(chunk) > length:
                    raise ObjectStorageError("S3 returned more than the requested byte range")
                destination.write(chunk)
                total += len(chunk)
            if total != length:
                raise ObjectStorageError("S3 returned an incomplete byte range")
            return total
        finally:
            body.close()

    def stored_size(self, key: str) -> int:
        validate_object_key(key)
        try:
            resp = self._client.head_object(Bucket=self._bucket, Key=key)
        except self._client_error_cls as e:
            if _is_not_found(e):
                raise ObjectNotFoundError(f"key not found: {key!r}") from e
            raise ObjectStorageError(f"S3 head_object failed for {key!r}") from e
        return int(resp.get("ContentLength", 0))

    def delete(self, key: str) -> None:
        validate_object_key(key)
        # S3 delete_object is idempotent — returns success even
        # for missing keys, matching our contract.
        self._client.delete_object(Bucket=self._bucket, Key=key)

    def exists(self, key: str) -> bool:
        validate_object_key(key)
        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
        except self._client_error_cls as e:
            if _is_not_found(e):
                return False
            raise ObjectStorageError(f"S3 head_object failed for {key!r}") from e
        return True

    def generate_download_url(
        self,
        key: str,
        *,
        expires_in_seconds: int = 300,
    ) -> str:
        """Return a boto3-signed GET URL. Clamped to S3's 7-day
        hard ceiling (604_800 s) — anything longer would raise
        an SDK error at generate time; we clamp proactively so
        callers get predictable semantics across backends."""
        validate_object_key(key)
        if expires_in_seconds <= 0:
            raise ValueError("expires_in_seconds must be positive")
        clamped = min(expires_in_seconds, 7 * 24 * 3600)
        try:
            return self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=clamped,
            )
        except self._client_error_cls as e:
            raise ObjectStorageError(f"S3 generate_presigned_url failed for {key!r}") from e

    def usage(self, *, complete: bool = False) -> StorageUsage:
        return self.usage_for_prefix("", complete=complete)

    def usage_for_prefix(self, prefix: str, *, complete: bool = False) -> StorageUsage:
        """Paginate ``list_objects_v2`` and sum ``ContentLength``.
        Skips reserved health-probe keys so the report reflects
        user-visible storage. Hard-capped at
        ``_USAGE_MAX_OBJECTS`` to prevent a production bucket
        with millions of objects from blocking the request
        thread; when the cap is hit the result is marked
        ``truncated=True``. ``complete=True`` (authoritative
        metering) walks every page instead. Errors log a warning and return a
        truncated zero-usage report — the admin tile should stay
        renderable + operators can cross-reference the health
        tile for "why is my bucket unreachable"."""
        total_bytes = 0
        count = 0
        reserved = 0
        truncated = False
        deadline = None if complete else time.monotonic() + _USAGE_INTERACTIVE_MAX_SECONDS
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            outer_break = False
            for page in paginator.paginate(
                Bucket=self._bucket, **({"Prefix": prefix} if prefix else {})
            ):
                for obj in page.get("Contents") or ():
                    key = obj.get("Key", "")
                    size = int(obj.get("Size", 0))
                    if key in _S3_RESERVED_KEYS:
                        reserved += 1
                        continue
                    total_bytes += size
                    count += 1
                    if not complete and (
                        count >= _USAGE_MAX_OBJECTS
                        or (deadline is not None and time.monotonic() >= deadline)
                    ):
                        truncated = True
                        outer_break = True
                        break
                if outer_break:
                    break
        except self._client_error_cls as e:
            # Bucket not accessible — surface an empty report so
            # the admin tile doesn't break. Log at WARNING so
            # operators diagnosing an unreachable bucket have
            # something in the server logs to grep for; the
            # health tile probe is the dedicated surface.
            import logging

            logging.getLogger(__name__).warning(
                "S3 usage() ClientError on bucket %r: %s",
                self._bucket,
                _error_code(e),
            )
            return StorageUsage(backend_type="s3", total_bytes=0, object_count=0, truncated=True)
        except Exception as e:
            import logging

            logging.getLogger(__name__).warning(
                "S3 usage() unexpected error on bucket %r: %s",
                self._bucket,
                type(e).__name__,
            )
            return StorageUsage(backend_type="s3", total_bytes=0, object_count=0, truncated=True)
        return StorageUsage(
            backend_type="s3",
            total_bytes=total_bytes,
            object_count=count,
            reserved_keys_excluded=reserved,
            truncated=truncated,
        )

    def health_check(self) -> ObjectStorageHealth:
        """Probe the bucket with a full put + get + delete round-
        trip at a reserved ``_health_probe`` key so ``writable=True``
        actually verifies write + read permissions, not just
        "bucket exists + credentials valid" (IAM roles scoped to
        read-only would otherwise pass). The probe is a 2-byte
        object (``ok``), always deleted after the probe; total
        billing impact is negligible at health-check cadence.
        Error details are scrubbed through the S3 error code
        (never the raw ``str(e)``) so AWS SDK diagnostics can't
        leak bucket ARNs or partial keys into admin output.
        Never raises."""
        probe_key = "_health_probe"
        try:
            self._client.put_object(Bucket=self._bucket, Key=probe_key, Body=b"ok")
            resp = self._client.get_object(Bucket=self._bucket, Key=probe_key)
            if resp["Body"].read() != b"ok":
                return ObjectStorageHealth(
                    backend_type="s3",
                    writable=False,
                    error="probe round-trip did not return expected bytes",
                )
            self._client.delete_object(Bucket=self._bucket, Key=probe_key)
            return ObjectStorageHealth(backend_type="s3", writable=True)
        except self._client_error_cls as e:
            # Best-effort cleanup — probe may have landed partway.
            try:
                self._client.delete_object(Bucket=self._bucket, Key=probe_key)
            except Exception:
                pass
            code = e.response.get("Error", {}).get("Code", "") if hasattr(e, "response") else ""
            detail = f"probe failed: {code}" if code else "probe failed"
            return ObjectStorageHealth(backend_type="s3", writable=False, error=detail)
        except Exception as e:
            # Non-S3 exceptions (e.g. socket.gaierror on DNS
            # failure). Use type name rather than str(e) so
            # unusual error messages can't carry credentials.
            return ObjectStorageHealth(
                backend_type="s3",
                writable=False,
                error=type(e).__name__,
            )

    def list(self, prefix: str = "") -> Iterator[str]:
        if prefix:
            clean = prefix.rstrip("/")
            if clean:
                validate_object_key(clean)
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            for obj in page.get("Contents") or ():
                yield obj["Key"]


def _error_code(err: Exception) -> str:
    """Extract the short S3 error code from a boto3 ClientError so
    operator log lines don't need the full SDK traceback."""
    response = getattr(err, "response", None) or {}
    code = response.get("Error", {}).get("Code", "")
    return str(code) or type(err).__name__


def _is_not_found(err: Exception) -> bool:
    """Check a boto3 ClientError for a ``NoSuchKey`` / ``404`` shape."""
    response = getattr(err, "response", None) or {}
    code = response.get("Error", {}).get("Code", "")
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in {"NoSuchKey", "NotFound", "404"} or status == 404
