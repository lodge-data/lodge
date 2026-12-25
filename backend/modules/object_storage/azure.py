"""Azure Blob Storage backend with identity-first authentication."""

from __future__ import annotations

import base64
import io
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import IO, TYPE_CHECKING, Any, Iterator, Optional, Union, cast
from urllib.parse import urlparse

from backend.modules.object_storage.base import (
    HEALTH_PROBE_KEY_AZURE,
    ObjectNotFoundError,
    ObjectStorageBackend,
    ObjectStorageError,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
    validate_byte_range,
    validate_object_key,
)

if TYPE_CHECKING:
    from backend.modules.asset_graph.runtime.deadline import GraphExecutionDeadline

logger = logging.getLogger(__name__)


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


_RESERVED_KEYS = frozenset({HEALTH_PROBE_KEY_AZURE})
_USAGE_MAX_OBJECTS = 100_000
_USAGE_INTERACTIVE_MAX_SECONDS = 8.0
_GRAPH_UPLOAD_TIMEOUT_SECONDS = 300
_GRAPH_DOWNLOAD_TIMEOUT_SECONDS = 30
_GRAPH_BLOCK_BYTES = 4 * 1024 * 1024


def _graph_upload_timeout_seconds() -> int:
    deadline = active_graph_deadline()
    if deadline is None:
        return _GRAPH_UPLOAD_TIMEOUT_SECONDS
    return max(1, min(_GRAPH_UPLOAD_TIMEOUT_SECONDS, int(deadline.remaining_seconds())))


def _graph_download_timeout_seconds() -> int:
    """Bound each Azure graph read, respecting an active worker deadline."""
    deadline = active_graph_deadline()
    if deadline is None:
        return _GRAPH_DOWNLOAD_TIMEOUT_SECONDS
    return max(1, min(_GRAPH_DOWNLOAD_TIMEOUT_SECONDS, int(deadline.remaining_seconds())))


def _upload_graph_stream(blob, payload: IO[bytes], *, content_type: Optional[str]) -> None:
    """Upload graph blocks with a fresh remaining timeout for every request."""
    block_ids: list[str] = []
    index = 0
    while True:
        deadline = active_graph_deadline()
        if deadline is not None:
            deadline.check()
        chunk = payload.read(_GRAPH_BLOCK_BYTES)
        if not chunk:
            break
        if deadline is not None:
            deadline.check()
        block_id = base64.b64encode(f"lodge-graph-{index:08d}".encode()).decode()
        timeout = _graph_upload_timeout_seconds()
        blob.stage_block(
            block_id=block_id,
            data=chunk,
            timeout=timeout,
            connection_timeout=timeout,
            read_timeout=timeout,
        )
        block_ids.append(block_id)
        index += 1
    deadline = active_graph_deadline()
    if deadline is not None:
        deadline.check()
    from azure.storage.blob import ContentSettings

    timeout = _graph_upload_timeout_seconds()
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "connection_timeout": timeout,
        "read_timeout": timeout,
    }
    if content_type:
        kwargs["content_settings"] = ContentSettings(content_type=content_type)
    if not block_ids:
        blob.upload_blob(b"", overwrite=True, **kwargs)
        return
    from azure.storage.blob import BlobBlock

    blob.commit_block_list([BlobBlock(block_id=block_id) for block_id in block_ids], **kwargs)


class AzureBlobBackendUnavailableError(ObjectStorageError):
    """Raised when the Azure SDK is unavailable for an Azure deployment."""


class AzureBlobBackend(ObjectStorageBackend):
    """Store Lodge objects in one Azure Blob container.

    ``DefaultAzureCredential`` is used when no connection string is supplied.
    It consumes ``az login`` on a developer machine and managed identity in a
    deployed workload, avoiding durable cloud secrets in Lodge configuration.
    """

    def __init__(
        self,
        container: str,
        *,
        account_url: Optional[str] = None,
        connection_string: Optional[str] = None,
    ) -> None:
        try:
            from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient
        except ImportError as exc:
            raise AzureBlobBackendUnavailableError(
                "azure-identity and azure-storage-blob are required for the Azure "
                "object-storage backend. Install backend requirements or switch "
                "object_storage_backend back to 'local'."
            ) from exc

        if not container or not container.strip():
            raise ObjectStorageError("Azure backend requires a non-empty container name")
        if not connection_string and not account_url:
            raise ObjectStorageError(
                "Azure backend requires object_storage_azure_account_url when no "
                "connection string is configured"
            )

        self._not_found_cls = ResourceNotFoundError
        self._http_error_cls = HttpResponseError
        self._container_name = container.strip()
        self._account_key = _connection_string_value(connection_string, "AccountKey")
        if connection_string:
            self._service_client = BlobServiceClient.from_connection_string(
                connection_string,
                connection_timeout=_GRAPH_UPLOAD_TIMEOUT_SECONDS,
                read_timeout=_GRAPH_UPLOAD_TIMEOUT_SECONDS,
            )
        else:
            credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
            self._service_client = BlobServiceClient(
                account_url=str(account_url).rstrip("/"),
                credential=credential,
                connection_timeout=_GRAPH_UPLOAD_TIMEOUT_SECONDS,
                read_timeout=_GRAPH_UPLOAD_TIMEOUT_SECONDS,
            )
        self._container = self._service_client.get_container_client(self._container_name)
        self._account_name = _account_name(
            str(account_url or getattr(self._service_client, "url", "")),
            connection_string,
        )

    @property
    def container(self) -> str:
        return self._container_name

    def check_read_access(self) -> None:
        """Issue a read-only container metadata request for readiness probes."""
        self._container.get_container_properties()

    def put(
        self,
        key: str,
        data: Union[bytes, IO[bytes]],
        *,
        content_type: Optional[str] = None,
    ) -> StoredObject:
        validate_object_key(key)
        from azure.storage.blob import ContentSettings

        upload_timeout = _graph_upload_timeout_seconds()
        if isinstance(data, (bytes, bytearray)):
            byte_payload = bytes(data)
            payload: Union[bytes, IO[bytes]] = byte_payload
            size = len(byte_payload)
        else:
            payload = data
            size = -1
        try:
            blob = self._container.get_blob_client(key)
            if active_graph_deadline() is not None and hasattr(payload, "read"):
                _upload_graph_stream(
                    blob,
                    cast(IO[bytes], payload),
                    content_type=content_type,
                )
                return StoredObject(key=key, size=size, content_type=content_type)
            if content_type:
                blob.upload_blob(
                    payload,
                    overwrite=True,
                    content_settings=ContentSettings(content_type=content_type),
                    timeout=upload_timeout,
                    connection_timeout=upload_timeout,
                    read_timeout=upload_timeout,
                )
            else:
                blob.upload_blob(
                    payload,
                    overwrite=True,
                    timeout=upload_timeout,
                    connection_timeout=upload_timeout,
                    read_timeout=upload_timeout,
                )
        except self._http_error_cls as exc:
            raise ObjectStorageError(f"Azure upload failed for {key!r}") from exc
        return StoredObject(key=key, size=size, content_type=content_type)

    def get(self, key: str) -> bytes:
        validate_object_key(key)
        try:
            deadline = active_graph_deadline()
            if deadline is not None:
                deadline.check()
            timeout = _graph_download_timeout_seconds()
            downloader = self._container.get_blob_client(key).download_blob(
                timeout=timeout,
                connection_timeout=timeout,
                read_timeout=timeout,
            )
            payload = downloader.readall()
            if deadline is not None:
                deadline.check()
            return payload
        except self._not_found_cls as exc:
            raise ObjectNotFoundError(f"key not found: {key!r}") from exc
        except self._http_error_cls as exc:
            raise ObjectStorageError(f"Azure download failed for {key!r}") from exc

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        return self._download_to(key, destination)

    def download_range_to(
        self, key: str, destination: IO[bytes], *, offset: int, length: int
    ) -> int:
        validate_byte_range(offset, length)
        return self._download_to(key, destination, offset=offset, length=length)

    def _download_to(
        self,
        key: str,
        destination: IO[bytes],
        *,
        offset: int | None = None,
        length: int | None = None,
    ) -> int:
        validate_object_key(key)
        try:
            deadline = active_graph_deadline()
            if deadline is not None:
                deadline.check()
            timeout = _graph_download_timeout_seconds()
            bounds: dict[str, Any] = (
                {"offset": offset, "length": length} if offset is not None else {}
            )
            downloader = self._container.get_blob_client(key).download_blob(
                **bounds,
                timeout=timeout,
                connection_timeout=timeout,
                read_timeout=timeout,
            )
            total = 0
            for chunk in downloader.chunks():
                if deadline is not None:
                    deadline.check()
                if length is not None and total + len(chunk) > length:
                    raise ObjectStorageError("Azure returned more than the requested byte range")
                destination.write(chunk)
                total += len(chunk)
            if deadline is not None:
                deadline.check()
            if length is not None and total != length:
                raise ObjectStorageError("Azure returned an incomplete byte range")
            return total
        except self._not_found_cls as exc:
            raise ObjectNotFoundError(f"key not found: {key!r}") from exc
        except self._http_error_cls as exc:
            raise ObjectStorageError(f"Azure download failed for {key!r}") from exc

    def stored_size(self, key: str) -> int:
        validate_object_key(key)
        try:
            deadline = active_graph_deadline()
            if deadline is not None:
                deadline.check()
            timeout = _graph_download_timeout_seconds()
            size = int(
                self._container.get_blob_client(key)
                .get_blob_properties(
                    timeout=timeout,
                    connection_timeout=timeout,
                    read_timeout=timeout,
                )
                .size
            )
            if deadline is not None:
                deadline.check()
            return size
        except self._not_found_cls as exc:
            raise ObjectNotFoundError(f"key not found: {key!r}") from exc
        except self._http_error_cls as exc:
            raise ObjectStorageError(f"Azure properties lookup failed for {key!r}") from exc

    def delete(self, key: str) -> None:
        validate_object_key(key)
        try:
            self._container.get_blob_client(key).delete_blob(delete_snapshots="include")
        except self._not_found_cls:
            return
        except self._http_error_cls as exc:
            raise ObjectStorageError(f"Azure delete failed for {key!r}") from exc

    def exists(self, key: str) -> bool:
        validate_object_key(key)
        try:
            deadline = active_graph_deadline()
            if deadline is not None:
                deadline.check()
            timeout = _graph_download_timeout_seconds()
            exists = bool(
                self._container.get_blob_client(key).exists(
                    timeout=timeout,
                    connection_timeout=timeout,
                    read_timeout=timeout,
                )
            )
            if deadline is not None:
                deadline.check()
            return exists
        except self._http_error_cls as exc:
            raise ObjectStorageError(f"Azure existence check failed for {key!r}") from exc

    def generate_download_url(
        self,
        key: str,
        *,
        expires_in_seconds: int = 300,
    ) -> str:
        validate_object_key(key)
        if expires_in_seconds <= 0:
            raise ValueError("expires_in_seconds must be positive")
        from azure.storage.blob import BlobSasPermissions, generate_blob_sas

        now = datetime.now(timezone.utc)
        expiry = now + timedelta(seconds=min(expires_in_seconds, 7 * 24 * 3600))
        try:
            if self._account_key:
                token = generate_blob_sas(
                    account_name=self._account_name,
                    container_name=self._container_name,
                    blob_name=key,
                    account_key=self._account_key,
                    permission=BlobSasPermissions(read=True),
                    expiry=expiry,
                )
            else:
                delegation_key = self._service_client.get_user_delegation_key(
                    key_start_time=now - timedelta(minutes=5),
                    key_expiry_time=expiry,
                )
                token = generate_blob_sas(
                    account_name=self._account_name,
                    container_name=self._container_name,
                    blob_name=key,
                    user_delegation_key=delegation_key,
                    permission=BlobSasPermissions(read=True),
                    expiry=expiry,
                )
        except self._http_error_cls as exc:
            raise ObjectStorageError(f"Azure signed URL creation failed for {key!r}") from exc
        return f"{self._container.get_blob_client(key).url}?{token}"

    def usage(self, *, complete: bool = False) -> StorageUsage:
        return self.usage_for_prefix("", complete=complete)

    def usage_for_prefix(self, prefix: str, *, complete: bool = False) -> StorageUsage:
        total_bytes = count = reserved = 0
        deadline = None if complete else time.monotonic() + _USAGE_INTERACTIVE_MAX_SECONDS
        try:
            blobs = (
                self._container.list_blobs(name_starts_with=prefix)
                if prefix
                else self._container.list_blobs()
            )
            for blob in blobs:
                if blob.name in _RESERVED_KEYS:
                    reserved += 1
                    continue
                total_bytes += int(blob.size or 0)
                count += 1
                if not complete and (
                    count >= _USAGE_MAX_OBJECTS
                    or (deadline is not None and time.monotonic() >= deadline)
                ):
                    return StorageUsage("azure", total_bytes, count, reserved, True)
        except Exception as exc:  # user-facing metric must remain renderable
            logger.warning(
                "Azure usage() failed on container %r: %s", self._container_name, type(exc).__name__
            )
            return StorageUsage("azure", 0, 0, truncated=True)
        return StorageUsage("azure", total_bytes, count, reserved)

    def health_check(self) -> ObjectStorageHealth:
        probe = self._container.get_blob_client(HEALTH_PROBE_KEY_AZURE)
        try:
            probe.upload_blob(io.BytesIO(b"ok"), overwrite=True)
            if probe.download_blob().readall() != b"ok":
                return ObjectStorageHealth(
                    backend_type="azure",
                    writable=False,
                    error="probe round-trip did not return expected bytes",
                )
            probe.delete_blob(delete_snapshots="include")
            return ObjectStorageHealth(backend_type="azure", writable=True)
        except Exception as exc:
            try:
                probe.delete_blob(delete_snapshots="include")
            except Exception:
                pass
            return ObjectStorageHealth(
                backend_type="azure",
                writable=False,
                error=f"probe failed: {_azure_error_code(exc)}",
            )

    def list(self, prefix: str = "") -> Iterator[str]:
        if prefix:
            clean = prefix.rstrip("/")
            if clean:
                validate_object_key(clean)
        try:
            for blob in self._container.list_blobs(name_starts_with=prefix):
                yield str(blob.name)
        except self._http_error_cls as exc:
            raise ObjectStorageError("Azure object listing failed") from exc


def _connection_string_value(connection_string: Optional[str], key: str) -> Optional[str]:
    if not connection_string:
        return None
    for segment in connection_string.split(";"):
        name, separator, value = segment.partition("=")
        if separator and name.strip().lower() == key.lower():
            return value.strip() or None
    return None


def _account_name(account_url: str, connection_string: Optional[str]) -> str:
    configured = _connection_string_value(connection_string, "AccountName")
    if configured:
        return configured
    hostname = urlparse(account_url).hostname or ""
    account = hostname.split(".", 1)[0]
    if not account:
        raise ObjectStorageError("Could not determine Azure storage account name")
    return account


def _azure_error_code(exc: BaseException) -> str:
    return str(getattr(exc, "error_code", "") or type(exc).__name__)


__all__ = ["AzureBlobBackend", "AzureBlobBackendUnavailableError"]
