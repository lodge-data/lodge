"""
Google Drive connector implementing StorageProvider.

Authenticates with OAuth2 credentials (stored encrypted in the database),
lists files via the Drive API, and downloads content for the ingestion
pipeline. Google Docs are exported as plain text; regular files are
downloaded as raw bytes.

The Google API client is synchronous, so all calls are wrapped in
asyncio.to_thread to keep the async interface.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import AsyncIterator, Callable, Optional

from googleapiclient.http import MediaIoBaseDownload

from backend.core.connectors.providers.google_drive.admin_listing import (
    list_folders_sync,
    list_shared_drives_sync,
)
from backend.core.connectors.providers.google_drive.ancestry import folder_ancestry_sync
from backend.core.connectors.providers.google_drive.auth import build_drive_service
from backend.core.connectors.providers.google_drive.download import read_drive_file_sync
from backend.core.connectors.providers.google_drive.metadata import (
    GOOGLE_FOLDER_MIME,
    drive_file_to_info,
    folder_query,
    should_include_drive_file,
)
from backend.core.connectors.providers.google_drive.selection import (
    DriveSelectionMixin,
    DriveSelectionUnreadable,
    has_extension,
)
from backend.core.connectors.providers.google_drive.sheet_tabs import (
    SheetTab,
    sheet_tab_ids_sync,
    sheet_tabs_sync,
)
from backend.core.connectors.sources.skipped_items import SkippedItems
from backend.core.storage.base import FileInfo, StorageProvider

logger = logging.getLogger(__name__)

_FIELDS = (
    "nextPageToken, files(id, name, mimeType, size, modifiedTime, "
    "createdTime, md5Checksum, parents)"
)
__all__ = [
    "DriveSelectionUnreadable",
    "GoogleDriveStorageProvider",
]


class GoogleDriveStorageProvider(DriveSelectionMixin, StorageProvider):
    # Nothing chosen unless __init__ says otherwise.
    _folder_ids: list[str] = []
    _file_ids: list[str] = []

    def __init__(
        self,
        credentials: dict,
        folder_id: str | None = None,
        drive_id: str | None = None,
        *,
        folder_ids: list[str] | None = None,
        file_ids: list[str] | None = None,
        skipped_items: SkippedItems | None = None,
        chosen_names: dict[str, str] | None = None,
    ):
        """
        Args:
            credentials: dict with client_id, client_secret, refresh_token
            folder_id: optional regular folder ID to scope to (becomes a
                'parents' clause in the Drive query)
            drive_id: optional shared drive ID to scope to (becomes driveId
                + corpora="drive" on the Drive list call)
        Both can be set together: a folder inside a shared drive needs
        drive_id + folder_id.
            skipped_items: where to record a chosen folder or file Google
                refuses as missing or not shared, or that is in the trash, so
                the rest of the selection still syncs. When None, such a
                refusal raises.
            chosen_names: where to record the name of each chosen file read,
                by its id, so pages can name files stored by id alone.
        """
        self._credentials = credentials
        self._folder_id = folder_id
        self._drive_id = drive_id
        # Chosen folders (each walked with everything inside) and single files.
        # When either is set, only they are read; nothing else in the drive is.
        self._folder_ids = [value for value in (folder_ids or []) if value]
        self._file_ids = [value for value in (file_ids or []) if value]
        self._skipped_items = skipped_items
        self._chosen_names = chosen_names
        self._saved_names = None
        self._last_refusal_status = 404
        self._login = None
        self._refused = []
        self._service = None
        self._folder_ancestry_cache: dict[str, list[dict[str, str]]] = {}

    def _get_service(self):
        if self._service is None:
            self._service = build_drive_service(self._credentials)
        return self._service

    def _file_to_info(
        self,
        f: dict,
        *,
        provider_ancestry: list[dict[str, str]] | None = None,
    ) -> FileInfo:
        return drive_file_to_info(
            f,
            ancestry_resolver=self._folder_ancestry_sync,
            provider_ancestry=provider_ancestry,
        )

    def _folder_ancestry_sync(self, folder_id: str | None) -> list[dict[str, str]]:
        if not folder_id or folder_id == "root":
            return []
        if folder_id not in self._folder_ancestry_cache:
            self._folder_ancestry_cache[folder_id] = folder_ancestry_sync(
                self._get_service(), folder_id
            )
        return self._folder_ancestry_cache[folder_id]

    def _should_include(self, f: dict) -> bool:
        """Filter out only items we can never ingest.

        Per-category routing now happens in the worker dispatch loop, so the
        provider returns everything else (text files, spreadsheets, media)
        and lets the connector's ingest config decide what to process.
        """
        return should_include_drive_file(f)

    def _scoped_query(self, base: str) -> str:
        """Append a parent-folder filter when folder_id is set."""
        if self._folder_id:
            return f"{base} and {self._folder_query(self._folder_id)}"
        return base

    @staticmethod
    def _folder_query(folder_id: str) -> str:
        return folder_query(folder_id)

    def _drive_kwargs(self) -> dict:
        """Drive list kwargs for shared-drive scoping."""
        kwargs: dict = {
            "supportsAllDrives": True,
            "includeItemsFromAllDrives": True,
        }
        if self._drive_id:
            kwargs["driveId"] = self._drive_id
            kwargs["corpora"] = "drive"
        elif self.has_selection:
            # Chosen folders can sit in My Drive and in several shared drives.
            kwargs["corpora"] = "allDrives"
        return kwargs

    @staticmethod
    def _raise_if_cancelled(should_cancel: Optional[Callable[[], bool]]) -> None:
        if should_cancel is not None and should_cancel():
            raise asyncio.CancelledError("Google Drive listing cancelled")

    def _list_page_sync(self, query: str, page_token: str | None) -> dict:
        """One page of Drive's file listing for ``query``, newest first."""
        kwargs: dict = {
            "q": query,
            "pageSize": 1000,
            "fields": _FIELDS,
            "orderBy": "modifiedTime desc",
            **self._drive_kwargs(),
        }
        if page_token:
            kwargs["pageToken"] = page_token
        return self._get_service().files().list(**kwargs).execute()

    def _list_files_page_sync(
        self,
        *,
        scoped_query: str,
        page_token: str | None,
        extensions: Optional[list[str]],
    ) -> tuple[list[FileInfo], str | None]:
        response = self._list_page_sync(scoped_query, page_token)
        files = response.get("files", [])
        results: list[FileInfo] = []
        for f in files:
            if not self._should_include(f):
                continue
            info = self._file_to_info(f)
            if has_extension(info, extensions):
                results.append(info)
        return results, response.get("nextPageToken")

    def _list_files_sync(
        self,
        query: str,
        extensions: Optional[list[str]] = None,
        *,
        recursive_scope: bool = True,
    ) -> list[FileInfo]:
        if self._folder_id and recursive_scope:
            return self._list_folder_tree_sync(self._folder_id, extensions)

        results: list[FileInfo] = []
        page_token = None

        scoped_query = self._scoped_query(query)

        while True:
            page_results, page_token = self._list_files_page_sync(
                scoped_query=scoped_query,
                page_token=page_token,
                extensions=extensions,
            )
            results.extend(page_results)
            if not page_token:
                break

        logger.info("Listed %d files from Google Drive", len(results))
        return results

    def _list_folder_tree_sync(
        self,
        folder_id: str,
        extensions: Optional[list[str]] = None,
    ) -> list[FileInfo]:
        results: list[FileInfo] = []
        self._walk_folder_sync(
            folder_id=folder_id,
            ancestry=self._folder_ancestry_sync(folder_id),
            results=results,
            extensions=extensions,
            seen_folder_ids=set(),
        )
        logger.info("Listed %d files from Google Drive folder tree %s", len(results), folder_id)
        return results

    def _walk_folder_sync(
        self,
        *,
        folder_id: str,
        ancestry: list[dict[str, str]],
        results: list[FileInfo],
        extensions: Optional[list[str]],
        seen_folder_ids: set[str],
    ) -> None:
        if folder_id in seen_folder_ids:
            logger.warning("Skipping repeated Google Drive folder during traversal: %s", folder_id)
            return
        seen_folder_ids.add(folder_id)

        page_token: str | None = None
        while True:
            page_files, child_folders, page_token = self._list_folder_page_sync(
                folder_id=folder_id,
                ancestry=ancestry,
                page_token=page_token,
                extensions=extensions,
            )
            results.extend(page_files)
            for child_id, child_ancestry in child_folders:
                self._walk_folder_sync(
                    folder_id=child_id,
                    ancestry=child_ancestry,
                    results=results,
                    extensions=extensions,
                    seen_folder_ids=seen_folder_ids,
                )
            if not page_token:
                break

    def _list_folder_page_sync(
        self,
        *,
        folder_id: str,
        ancestry: list[dict[str, str]],
        page_token: str | None,
        extensions: Optional[list[str]],
    ) -> tuple[list[FileInfo], list[tuple[str, list[dict[str, str]]]], str | None]:
        query = f"trashed = false and {self._folder_query(folder_id)}"
        response = self._list_page_sync(query, page_token)
        files = response.get("files", [])
        page_files: list[FileInfo] = []
        child_folders: list[tuple[str, list[dict[str, str]]]] = []
        for f in files:
            mime_type = f.get("mimeType", "")
            file_id = f.get("id")
            if mime_type == GOOGLE_FOLDER_MIME and file_id:
                child = {"id": str(file_id), "name": str(f.get("name") or file_id)}
                child_folders.append((str(file_id), [*ancestry, child]))
                continue

            if not self._should_include(f):
                continue
            info = self._file_to_info(f, provider_ancestry=ancestry)
            if has_extension(info, extensions):
                page_files.append(info)
        return page_files, child_folders, response.get("nextPageToken")

    def _read_file_sync(self, file_id: str) -> bytes:
        return read_drive_file_sync(
            self._get_service(),
            file_id,
            downloader_cls=MediaIoBaseDownload,
        )

    # -- Async interface (wraps sync calls in thread executor) --

    async def sheet_tabs(self, file_id: str) -> list[SheetTab]:
        """Each tab's live title and ``gid`` in workbook order, for a native Google Sheet."""
        return await asyncio.to_thread(sheet_tabs_sync, self._credentials, file_id)

    async def sheet_tab_ids(self, file_id: str) -> dict[str, int]:
        """Each tab's id (the ``gid`` in its URL) by title, for a native Google Sheet."""
        return await asyncio.to_thread(sheet_tab_ids_sync, self._credentials, file_id)

    async def list_files(
        self, prefix: str = "", extensions: Optional[list[str]] = None
    ) -> list[FileInfo]:
        if not prefix and self.has_selection:
            return [item async for item in self._iter_selection(extensions, should_cancel=None)]
        if prefix:
            return await asyncio.to_thread(self._list_folder_tree_sync, prefix, extensions)
        query = "trashed = false"
        return await asyncio.to_thread(self._list_files_sync, query, extensions)

    async def iter_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
        *,
        should_cancel: Optional[Callable[[], bool]] = None,
    ) -> AsyncIterator[FileInfo]:
        """Stream Drive files one API page at a time.

        The sync/preview path can now surface listing progress as soon as the
        first page lands, and cancellation is checked before every subsequent
        Drive page request. `list_files()` stays available for older callers
        and tests that need a concrete list.
        """
        count = 0
        if not prefix and self.has_selection:
            async for file_info in self._iter_selection(extensions, should_cancel=should_cancel):
                count += 1
                yield file_info
            logger.info("Listed %d files from the chosen Google Drive folders and files", count)
            return
        folder_id = prefix or self._folder_id
        if folder_id:
            async for file_info in self._iter_folder_tree(
                folder_id,
                extensions,
                should_cancel=should_cancel,
            ):
                count += 1
                yield file_info
            logger.info("Listed %d files from Google Drive folder tree %s", count, folder_id)
            return

        scoped_query = self._scoped_query("trashed = false")
        page_token: str | None = None
        while True:
            self._raise_if_cancelled(should_cancel)
            page_files, page_token = await asyncio.to_thread(
                self._list_files_page_sync,
                scoped_query=scoped_query,
                page_token=page_token,
                extensions=extensions,
            )
            for file_info in page_files:
                self._raise_if_cancelled(should_cancel)
                count += 1
                yield file_info
            if not page_token:
                break

        logger.info("Listed %d files from Google Drive", count)

    async def _iter_folder_tree(
        self,
        folder_id: str,
        extensions: Optional[list[str]],
        *,
        should_cancel: Optional[Callable[[], bool]],
    ) -> AsyncIterator[FileInfo]:
        ancestry = await asyncio.to_thread(self._folder_ancestry_sync, folder_id)
        seen_folder_ids: set[str] = set()
        stack: list[tuple[str, list[dict[str, str]], str | None]] = [(folder_id, ancestry, None)]

        while stack:
            current_folder_id, current_ancestry, page_token = stack.pop()
            if page_token is None:
                if current_folder_id in seen_folder_ids:
                    logger.warning(
                        "Skipping repeated Google Drive folder during traversal: %s",
                        current_folder_id,
                    )
                    continue
                seen_folder_ids.add(current_folder_id)

            self._raise_if_cancelled(should_cancel)
            page_files, child_folders, next_page_token = await asyncio.to_thread(
                self._list_folder_page_sync,
                folder_id=current_folder_id,
                ancestry=current_ancestry,
                page_token=page_token,
                extensions=extensions,
            )
            if next_page_token:
                stack.append((current_folder_id, current_ancestry, next_page_token))
            for child_id, child_ancestry in reversed(child_folders):
                stack.append((child_id, child_ancestry, None))
            for file_info in page_files:
                self._raise_if_cancelled(should_cancel)
                yield file_info

    async def read_file(self, path: str) -> bytes:
        return await asyncio.to_thread(self._read_file_sync, path)

    async def write_file(self, path: str, data: bytes) -> FileInfo:
        raise NotImplementedError("Google Drive connector is read-only")

    async def delete_file(self, path: str) -> bool:
        raise NotImplementedError("Google Drive connector is read-only")

    async def list_changes_since(self, since: datetime, prefix: str = "") -> list[FileInfo]:
        iso = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        query = f"modifiedTime > '{iso}' and trashed = false"
        if prefix:
            query += f" and {self._folder_query(prefix)}"
        return await asyncio.to_thread(self._list_files_sync, query, None, recursive_scope=False)

    # -- Folder + shared drive listing for the admin folder picker --

    async def list_folders(
        self,
        parent: str = "root",
        page_token: str | None = None,
        drive_id: str | None = None,
    ) -> dict:
        """List immediate subfolders of `parent` for the folder picker.

        When `drive_id` is set, scopes to that shared drive (use "root" as
        the parent to list the drive's top-level folders).
        """
        service = self._get_service()
        return await asyncio.to_thread(
            list_folders_sync,
            service,
            parent,
            page_token,
            drive_id,
        )

    async def list_shared_drives(self, page_token: str | None = None) -> dict:
        """Enumerate shared drives the user has access to."""
        service = self._get_service()
        return await asyncio.to_thread(list_shared_drives_sync, service, page_token)
