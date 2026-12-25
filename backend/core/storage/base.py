import asyncio
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, AsyncIterator, Callable, Optional

from pydantic import BaseModel, Field


class FileInfo(BaseModel):
    path: str
    name: str = ""  # Human-readable filename (may differ from path)
    size: int
    modified_at: datetime
    mime_type: str
    # Provider-supplied content hash (e.g. Drive md5Checksum). When present
    # the media handler can register a file without downloading its bytes.
    content_hash: Optional[str] = None
    # Folder path is relative to the provider scope being synced. The provider
    # ancestry preserves stable provider IDs so moved/renamed folder context can
    # be audited without changing the file's dedup key (`path`).
    folder_path: Optional[str] = None
    provider_ancestry: list[dict[str, str]] = Field(default_factory=list)
    # Connector-side structured-table grouping metadata. Populated by the
    # stream reader/preview for spreadsheet files so handlers can keep
    # workbook tabs and CSV folder bundles auditable without changing
    # provider-specific source adapters.
    structured_group: Optional[dict[str, Any]] = None
    # When providers expose native cloud-document types, ``mime_type`` and
    # ``name`` describe the exported ingest bytes while these fields preserve
    # the provider-native identity for audit and lineage metadata.
    provider_mime_type: Optional[str] = None
    provider_original_name: Optional[str] = None


class StorageProvider(ABC):
    @abstractmethod
    async def list_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
    ) -> list[FileInfo]:
        """List files under the given prefix, optionally filtered by extension."""
        ...

    async def iter_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
        *,
        should_cancel: Optional[Callable[[], bool]] = None,
    ) -> AsyncIterator[FileInfo]:
        """Stream files under the given prefix.

        Providers with paginated upstream APIs should override this so long
        listings can report progress and stop between pages. The default keeps
        existing providers correct by adapting their list-based contract.
        """
        files = await self.list_files(prefix=prefix, extensions=extensions)
        for file_info in files:
            if should_cancel is not None and should_cancel():
                raise asyncio.CancelledError("File listing cancelled")
            yield file_info

    @abstractmethod
    async def read_file(self, path: str) -> bytes:
        """Read the full contents of a file and return as bytes."""
        ...

    @abstractmethod
    async def write_file(self, path: str, data: bytes) -> FileInfo:
        """Write data to a file at the given path. Creates parent directories if needed."""
        ...

    @abstractmethod
    async def delete_file(self, path: str) -> bool:
        """Delete a file at the given path. Returns True if the file was deleted."""
        ...

    @abstractmethod
    async def list_changes_since(
        self,
        since: datetime,
        prefix: str = "",
    ) -> list[FileInfo]:
        """List files modified since the given datetime."""
        ...
