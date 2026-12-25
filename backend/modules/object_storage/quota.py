"""Object-storage capacity wrapper."""

from __future__ import annotations

import io
import tempfile
import uuid
from typing import IO, TYPE_CHECKING, Iterator, Optional, Union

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
from backend.modules.object_storage.streaming import SizedStream


class StorageQuotaExceededError(ObjectStorageError):
    """Raised when a put would exceed the configured storage cap."""


class FreeStorageLimitReached(StorageQuotaExceededError):
    """A Free (or Growth trial) organization's file storage cap refused the write.

    Upgrading lifts it. ``trial`` says the organization is on a Growth trial,
    so the refusal is worded for the trial.
    """

    def __init__(self, message: str, *, trial: bool = False) -> None:
        super().__init__(message)
        self.trial = trial


HEALTH_PROBE_TENANT_ID = uuid.UUID(int=0)
HEALTH_PROBE_KEY = f"tenants/{HEALTH_PROBE_TENANT_ID}/.health_probe"


def _verify_consumed(inner: ObjectStorageBackend, key: str, payload) -> None:
    if isinstance(payload, SizedStream):
        try:
            payload.verify_complete()
        except BaseException:
            # The provider has returned a completed object. A short consumer
            # must not leave that invalid object behind or record its quota.
            inner.delete(key)
            raise


class StorageQuotaBackend(ObjectStorageBackend):
    """Decorator backend that hard-caps aggregate stored bytes.

    This is intentionally deployment-wide because object-storage usage
    is currently sampled at the backend level. In the managed hosting
    shape we are preparing first, each customer deployment can run with
    ``LODGE_DEPLOYMENT_MAX_TENANTS=1``, making this a practical storage
    cap for that customer without inventing fake per-tenant metering.
    """

    def __init__(self, inner: ObjectStorageBackend, *, max_bytes: int) -> None:
        if max_bytes < 0:
            raise ValueError("max_bytes must be >= 0")
        self._inner = inner
        self._max_bytes = max_bytes

    def _payload_size(
        self,
        data: Union[bytes, IO[bytes]],
    ) -> tuple[int, Union[bytes, IO[bytes]], IO[bytes] | None]:
        if isinstance(data, (bytes, bytearray)):
            payload = bytes(data)
            return len(payload), payload, None
        if isinstance(data, SizedStream):
            return data.remaining_size, data, None
        try:
            start = data.tell()
            data.seek(0, io.SEEK_END)
            size = data.tell() - start
            data.seek(start)
            return size, data, None
        except (AttributeError, OSError):
            spooled = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
            size = 0
            while True:
                chunk = data.read(1024 * 1024)
                if not chunk:
                    break
                spooled.write(chunk)
                size += len(chunk)
            spooled.seek(0)
            return size, spooled, spooled

    def _existing_size(self, key: str) -> int:
        try:
            return self._inner.stored_size(key)
        except ObjectNotFoundError:
            return 0

    def put(
        self,
        key: str,
        data: Union[bytes, IO[bytes]],
        *,
        content_type: Optional[str] = None,
    ) -> StoredObject:
        incoming_size, payload, owned_payload = self._payload_size(data)
        try:
            usage = self._inner.usage(complete=True)
            if usage.truncated:
                raise StorageQuotaExceededError(
                    "object storage limit cannot be enforced because usage is truncated"
                )
            projected = usage.total_bytes - self._existing_size(key) + incoming_size
            if projected > self._max_bytes:
                raise StorageQuotaExceededError(
                    "object storage limit exceeded: "
                    f"current={usage.total_bytes}, incoming={incoming_size}, "
                    f"limit={self._max_bytes}"
                )
            result = self._inner.put(key, payload, content_type=content_type)
            _verify_consumed(self._inner, key, payload)
            return result
        finally:
            if owned_payload is not None:
                owned_payload.close()

    def get(self, key: str) -> bytes:
        return self._inner.get(key)

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        return self._inner.download_to(key, destination)

    def range_reader(self, key: str) -> RangeReader:
        return self._inner.range_reader(key)

    def download_range_to(
        self, key: str, destination: IO[bytes], *, offset: int, length: int
    ) -> int:
        return self._inner.download_range_to(key, destination, offset=offset, length=length)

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
        return self._inner.generate_download_url(key, expires_in_seconds=expires_in_seconds)

    def usage_for_prefix(self, prefix: str, *, complete: bool = False) -> StorageUsage:
        return self._inner.usage_for_prefix(prefix, complete=complete)

    def usage(self, *, complete: bool = False) -> StorageUsage:
        return self._inner.usage(complete=complete)

    def health_check(self) -> ObjectStorageHealth:
        return self._inner.health_check()


class ResourceStorageQuotaBackend(StorageQuotaBackend):
    """Shared capacity admission inside encryption and tenant key scoping."""

    def __init__(
        self,
        inner: ObjectStorageBackend,
        *,
        tenant_scoped: bool,
        deployment_max_bytes: int | None = None,
    ) -> None:
        super().__init__(inner, max_bytes=0)
        self._tenant_scoped = tenant_scoped
        self._deployment_max_bytes = deployment_max_bytes

    def put(
        self, key: str, data: Union[bytes, IO[bytes]], *, content_type: Optional[str] = None
    ) -> StoredObject:
        from backend.core.middleware.tenant_context import get_tenant_id
        from backend.modules.metering.admission import AdmissionRefused
        from backend.modules.object_storage.capacity import storage_capacity
        from backend.modules.object_storage.tenant_scoped import current_storage_scope_prefix
        from backend.modules.object_storage.usage import tenant_storage_usage

        tenant_id = get_tenant_id()
        if self._tenant_scoped:
            scope_prefix = current_storage_scope_prefix()
            if not key.startswith(scope_prefix):
                raise StorageQuotaExceededError("Storage key is outside the current scope")
            if tenant_id == HEALTH_PROBE_TENANT_ID and key == HEALTH_PROBE_KEY:
                return self._inner.put(key, data, content_type=content_type)
            if tenant_id == HEALTH_PROBE_TENANT_ID:
                raise StorageQuotaExceededError("The health tenant cannot store customer objects")

        incoming_size, payload, owned_payload = self._payload_size(data)
        try:
            with storage_capacity(
                tenant_id=tenant_id,
                tenant_usage_complete=self._tenant_scoped,
                # Only seeding and stale reconcile list; both are authoritative.
                usage=lambda scope: (
                    tenant_storage_usage(self._inner, scope, complete=True)
                    if scope is not None
                    else self._inner.usage(complete=True)
                ),
                incoming_bytes=incoming_size,
                existing_bytes=lambda: self._stored_size_or_none(key),
                deployment_max_bytes=self._deployment_max_bytes,
            ):
                result = self._inner.put(key, payload, content_type=content_type)
                _verify_consumed(self._inner, key, payload)
                return result
        except AdmissionRefused as exc:
            raise StorageQuotaExceededError(exc.reason) from exc
        finally:
            if owned_payload is not None:
                owned_payload.close()

    def delete(self, key: str) -> None:
        from backend.core.middleware.tenant_context import get_tenant_id
        from backend.modules.object_storage.capacity import storage_release
        from backend.modules.object_storage.tenant_scoped import current_storage_scope_prefix

        tenant_id = get_tenant_id()
        if tenant_id == HEALTH_PROBE_TENANT_ID:
            self._inner.delete(key)
            return
        # The tenant's gauge counts only its own prefix; any other key (a
        # tenantless job cleaning up) frees deployment capacity alone.
        owned = (
            tenant_id is not None
            and self._tenant_scoped
            and key.startswith(current_storage_scope_prefix())
        )
        with storage_release(
            tenant_id=tenant_id if owned else None,
            tenant_usage_complete=self._tenant_scoped,
            stored_bytes=lambda: self._stored_size_or_none(key),
            deployment_max_bytes=self._deployment_max_bytes,
        ):
            self._inner.delete(key)

    def _stored_size_or_none(self, key: str) -> int | None:
        try:
            return self._inner.stored_size(key)
        except ObjectNotFoundError:
            return None


__all__ = [
    "FreeStorageLimitReached",
    "HEALTH_PROBE_KEY",
    "HEALTH_PROBE_TENANT_ID",
    "StorageQuotaBackend",
    "StorageQuotaExceededError",
    "ResourceStorageQuotaBackend",
]
