"""Read-only Azure Blob provider for connector ingestion."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable, Optional
from urllib.parse import urlparse

from backend.core.storage.base import FileInfo, StorageProvider
from backend.core.storage.object_names import folder_path, guess_mime, has_allowed_extension


class AzureBlobConfigError(RuntimeError):
    """Raised when Azure Blob connector configuration is incomplete."""


class AzureBlobStorageProvider(StorageProvider):
    """Read objects from one Azure container, optionally below a prefix."""

    def __init__(
        self,
        credentials: dict[str, Any],
        account_url: str,
        container: str,
        prefix: Optional[str] = None,
    ) -> None:
        if not account_url:
            raise AzureBlobConfigError("Azure storage account URL is required.")
        if not container:
            raise AzureBlobConfigError("Azure Blob container name is required.")
        try:
            from azure.core.credentials import AzureNamedKeyCredential
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient
        except ImportError as exc:
            raise AzureBlobConfigError(
                "azure-identity and azure-storage-blob must be installed."
            ) from exc

        account_url = validated_account_url(account_url)
        account_name = (urlparse(account_url).hostname or "").split(".", 1)[0]
        connection_string = str(credentials.get("connection_string") or "").strip()
        sas_token = str(credentials.get("sas_token") or "").strip()
        if connection_string:
            values = _connection_string_values(connection_string)
            if values.get("blobendpoint"):
                raise AzureBlobConfigError(
                    "Custom BlobEndpoint values are not allowed in connector connection strings."
                )
            if values.get("accountname") != account_name:
                raise AzureBlobConfigError(
                    "Connection-string AccountName must match the configured account URL."
                )
            if values.get("accountkey"):
                credential: Any = AzureNamedKeyCredential(account_name, values["accountkey"])
            elif values.get("sharedaccesssignature"):
                credential = values["sharedaccesssignature"].lstrip("?")
            else:
                raise AzureBlobConfigError(
                    "Connection string requires AccountKey or SharedAccessSignature."
                )
            service = BlobServiceClient(account_url=account_url, credential=credential)
        else:
            credential = sas_token.lstrip("?") or DefaultAzureCredential(
                exclude_interactive_browser_credential=True
            )
            service = BlobServiceClient(account_url=account_url.rstrip("/"), credential=credential)
        self._container = service.get_container_client(container)
        self._prefix = (prefix or "").lstrip("/")

    def build_container_client_sync(self) -> Any:
        return self._container

    async def list_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
    ) -> list[FileInfo]:
        return [item async for item in self.iter_files(prefix=prefix, extensions=extensions)]

    async def iter_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
        *,
        should_cancel: Optional[Callable[[], bool]] = None,
    ) -> AsyncIterator[FileInfo]:
        effective_prefix = self._effective_prefix(prefix)
        pager = self._container.list_blobs(name_starts_with=effective_prefix).by_page()
        while True:
            if should_cancel is not None and should_cancel():
                raise asyncio.CancelledError("Azure Blob listing cancelled")
            page = await asyncio.to_thread(_next_page, pager)
            if page is None:
                return
            for blob in page:
                name = str(blob.name)
                if int(blob.size or 0) == 0 and name.endswith("/"):
                    continue
                if extensions and not has_allowed_extension(name, extensions):
                    continue
                modified = blob.last_modified or datetime.now(timezone.utc)
                if modified.tzinfo is None:
                    modified = modified.replace(tzinfo=timezone.utc)
                yield FileInfo(
                    path=name,
                    name=name.rsplit("/", 1)[-1],
                    size=int(blob.size or 0),
                    modified_at=modified,
                    mime_type=(
                        getattr(getattr(blob, "content_settings", None), "content_type", None)
                        or guess_mime(name)
                    ),
                    content_hash=str(blob.etag).strip('"') if blob.etag else None,
                    folder_path=folder_path(name),
                    provider_ancestry=[],
                )

    async def read_file(self, path: str) -> bytes:
        return await asyncio.to_thread(
            lambda: self._container.get_blob_client(path).download_blob().readall()
        )

    async def write_file(self, path: str, data: bytes) -> FileInfo:
        raise NotImplementedError("Azure Blob connector is read-only; write_file is unsupported.")

    async def delete_file(self, path: str) -> bool:
        raise NotImplementedError("Azure Blob connector is read-only; delete_file is unsupported.")

    async def list_changes_since(
        self,
        since: datetime,
        prefix: str = "",
    ) -> list[FileInfo]:
        return [item async for item in self.iter_files(prefix=prefix) if item.modified_at > since]

    def _effective_prefix(self, runtime_prefix: str) -> str:
        runtime = (runtime_prefix or "").lstrip("/")
        if self._prefix and runtime:
            return f"{self._prefix.rstrip('/')}/{runtime}"
        return runtime or self._prefix


def _next_page(pager: Any) -> Optional[list[Any]]:
    try:
        return list(next(pager))
    except StopIteration:
        return None


_AZURE_BLOB_SUFFIXES = (
    ".blob.core.windows.net",
    ".blob.core.usgovcloudapi.net",
    ".blob.core.chinacloudapi.cn",
    ".blob.core.cloudapi.de",
)
_ACCOUNT_NAME_RE = re.compile(r"^[a-z0-9]{3,24}$")


def validated_account_url(value: str) -> str:
    """Return ``https://<host>`` for a bare Azure Blob endpoint, else raise."""
    parsed = urlparse(value.strip())
    hostname = parsed.hostname or ""
    account_name = hostname.split(".", 1)[0]
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or not _ACCOUNT_NAME_RE.fullmatch(account_name)
        or not any(hostname == f"{account_name}{suffix}" for suffix in _AZURE_BLOB_SUFFIXES)
    ):
        raise AzureBlobConfigError(
            "Azure account URL must be an HTTPS Azure Blob service endpoint."
        )
    return f"https://{hostname}"


def _connection_string_values(value: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for segment in value.split(";"):
        key, separator, item = segment.partition("=")
        if separator:
            values[key.strip().lower()] = item.strip()
    return values


__all__ = ["AzureBlobConfigError", "AzureBlobStorageProvider", "validated_account_url"]
