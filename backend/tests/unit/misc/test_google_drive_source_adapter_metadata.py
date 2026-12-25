"""Tests for Google Drive provider metadata, listing, and read behavior."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.core.connectors.providers.google_drive import GoogleDriveStorageProvider
from backend.tests.unit.misc.google_drive_source_adapter_test_helpers import FakeDriveService

pytestmark = pytest.mark.unit


class TestGoogleDriveProviderMetadata:
    def test_google_native_sheet_file_info_describes_xlsx_export(self):
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._folder_ancestry_cache = {}

        info = provider._file_to_info(
            {
                "id": "sheet-1",
                "name": "Budget",
                "mimeType": "application/vnd.google-apps.spreadsheet",
                "modifiedTime": "2026-04-01T00:00:00Z",
            }
        )

        assert info.path == "sheet-1"
        assert info.name == "Budget.xlsx"
        assert info.mime_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assert info.provider_mime_type == "application/vnd.google-apps.spreadsheet"
        assert info.provider_original_name == "Budget"

    def test_google_native_doc_file_info_describes_docx_export(self):
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._folder_ancestry_cache = {}

        info = provider._file_to_info(
            {
                "id": "doc-1",
                "name": "Protocol",
                "mimeType": "application/vnd.google-apps.document",
                "modifiedTime": "2026-04-01T00:00:00Z",
            }
        )

        assert info.name == "Protocol.docx"
        assert info.mime_type == (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert info.provider_mime_type == "application/vnd.google-apps.document"

    def test_file_info_preserves_parent_folder_ancestry(self):
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._folder_ancestry_cache = {
            "folder-2": [
                {"id": "folder-1", "name": "Studies"},
                {"id": "folder-2", "name": "Interviews"},
            ]
        }

        info = provider._file_to_info(
            {
                "id": "drive-file-1",
                "name": "transcript.txt",
                "mimeType": "text/plain",
                "size": "42",
                "modifiedTime": "2026-04-01T00:00:00Z",
                "parents": ["folder-2"],
                "md5Checksum": "md5",
            }
        )

        assert info.path == "drive-file-1"
        assert info.folder_path == "Studies/Interviews"
        assert info.provider_ancestry == [
            {"id": "folder-1", "name": "Studies"},
            {"id": "folder-2", "name": "Interviews"},
        ]

    def test_scoped_folder_listing_recurses_and_preserves_folder_path(self):
        service = FakeDriveService(
            pages_by_query={
                "trashed = false and 'scope-folder' in parents": {
                    "files": [
                        {
                            "id": "folder-2",
                            "name": "Interviews",
                            "mimeType": "application/vnd.google-apps.folder",
                            "parents": ["scope-folder"],
                        },
                        {
                            "id": "file-direct",
                            "name": "overview.pdf",
                            "mimeType": "application/pdf",
                            "size": "10",
                            "modifiedTime": "2026-04-01T00:00:00Z",
                            "parents": ["scope-folder"],
                        },
                    ]
                },
                "trashed = false and 'folder-2' in parents": {
                    "files": [
                        {
                            "id": "file-nested",
                            "name": "transcript.txt",
                            "mimeType": "text/plain",
                            "size": "42",
                            "modifiedTime": "2026-04-02T00:00:00Z",
                            "parents": ["folder-2"],
                        }
                    ]
                },
            },
            folder_metadata={
                "scope-folder": {"id": "scope-folder", "name": "Study Root"},
            },
        )
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._folder_id = "scope-folder"
        provider._drive_id = None
        provider._service = service
        provider._folder_ancestry_cache = {}

        files = provider._list_files_sync("trashed = false")

        by_path = {file.path: file for file in files}
        assert set(by_path) == {"file-direct", "file-nested"}
        assert by_path["file-direct"].folder_path == "Study Root"
        assert by_path["file-direct"].provider_ancestry == [
            {"id": "scope-folder", "name": "Study Root"}
        ]
        assert by_path["file-nested"].folder_path == "Study Root/Interviews"
        assert by_path["file-nested"].provider_ancestry == [
            {"id": "scope-folder", "name": "Study Root"},
            {"id": "folder-2", "name": "Interviews"},
        ]
        assert [call["q"] for call in service.files_resource.list_calls] == [
            "trashed = false and 'scope-folder' in parents",
            "trashed = false and 'folder-2' in parents",
        ]

    @pytest.mark.asyncio
    async def test_iter_files_yields_each_page_before_fetching_next(self):
        service = FakeDriveService(
            pages_by_query={
                "trashed = false": {
                    "files": [
                        {
                            "id": "file-1",
                            "name": "one.txt",
                            "mimeType": "text/plain",
                            "size": "10",
                            "modifiedTime": "2026-04-01T00:00:00Z",
                        }
                    ],
                    "nextPageToken": "token-2",
                },
                "trashed = false page:token-2": {
                    "files": [
                        {
                            "id": "file-2",
                            "name": "two.txt",
                            "mimeType": "text/plain",
                            "size": "20",
                            "modifiedTime": "2026-04-02T00:00:00Z",
                        }
                    ]
                },
            },
            folder_metadata={},
        )
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._folder_id = None
        provider._drive_id = None
        provider._service = service
        provider._folder_ancestry_cache = {}

        iterator = provider.iter_files()
        first = await anext(iterator)

        assert first.path == "file-1"
        assert len(service.files_resource.list_calls) == 1

        second = await anext(iterator)

        assert second.path == "file-2"
        assert len(service.files_resource.list_calls) == 2

    @pytest.mark.asyncio
    async def test_iter_files_checks_cancel_before_next_page(self):
        service = FakeDriveService(
            pages_by_query={
                "trashed = false": {
                    "files": [
                        {
                            "id": "file-1",
                            "name": "one.txt",
                            "mimeType": "text/plain",
                            "size": "10",
                            "modifiedTime": "2026-04-01T00:00:00Z",
                        }
                    ],
                    "nextPageToken": "token-2",
                },
                "trashed = false page:token-2": {
                    "files": [
                        {
                            "id": "file-2",
                            "name": "two.txt",
                            "mimeType": "text/plain",
                            "size": "20",
                            "modifiedTime": "2026-04-02T00:00:00Z",
                        }
                    ]
                },
            },
            folder_metadata={},
        )
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._folder_id = None
        provider._drive_id = None
        provider._service = service
        provider._folder_ancestry_cache = {}
        cancel = False

        iterator = provider.iter_files(should_cancel=lambda: cancel)
        first = await anext(iterator)
        cancel = True

        assert first.path == "file-1"
        with pytest.raises(asyncio.CancelledError):
            await anext(iterator)
        assert len(service.files_resource.list_calls) == 1

    def test_read_file_exports_google_native_sheet_as_xlsx(self, monkeypatch):
        service = FakeDriveService(
            pages_by_query={},
            folder_metadata={
                "sheet-1": {
                    "id": "sheet-1",
                    "name": "Budget",
                    "mimeType": "application/vnd.google-apps.spreadsheet",
                }
            },
        )
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._service = service

        class _Downloader:
            def __init__(self, buf, request):
                self.buf = buf
                self.request = request

            def next_chunk(self):
                self.buf.write(self.request.payload)
                return None, True

        monkeypatch.setattr(
            "backend.core.connectors.providers.google_drive.MediaIoBaseDownload",
            _Downloader,
        )

        payload = provider._read_file_sync("sheet-1")

        assert payload == b"exported-office-bytes"
        assert service.files_resource.export_calls == [
            {
                "fileId": "sheet-1",
                "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            }
        ]

    def test_extension_filter_still_recurses_into_folders(self):
        service = FakeDriveService(
            pages_by_query={
                "trashed = false and 'scope-folder' in parents": {
                    "files": [
                        {
                            "id": "folder-2",
                            "name": "Interviews",
                            "mimeType": "application/vnd.google-apps.folder",
                            "parents": ["scope-folder"],
                        }
                    ]
                },
                "trashed = false and 'folder-2' in parents": {
                    "files": [
                        {
                            "id": "file-nested",
                            "name": "transcript.txt",
                            "mimeType": "text/plain",
                            "size": "42",
                            "modifiedTime": "2026-04-02T00:00:00Z",
                            "parents": ["folder-2"],
                        },
                        {
                            "id": "file-media",
                            "name": "interview.mp3",
                            "mimeType": "audio/mpeg",
                            "size": "100",
                            "modifiedTime": "2026-04-02T00:00:00Z",
                            "parents": ["folder-2"],
                        },
                    ]
                },
            },
            folder_metadata={
                "scope-folder": {"id": "scope-folder", "name": "Study Root"},
            },
        )
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._folder_id = "scope-folder"
        provider._drive_id = None
        provider._service = service
        provider._folder_ancestry_cache = {}

        files = provider._list_files_sync("trashed = false", extensions=[".txt"])

        assert [file.path for file in files] == ["file-nested"]
        assert files[0].folder_path == "Study Root/Interviews"

    @pytest.mark.asyncio
    async def test_list_folders_passes_shared_drive_scope(self):
        class _FolderRequest:
            def execute(self) -> dict[str, Any]:
                return {
                    "files": [{"id": "folder-1", "name": "Folder One"}],
                    "nextPageToken": "next-folder-page",
                }

        class _Files:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            def list(self, **kwargs: Any) -> _FolderRequest:
                self.calls.append(kwargs)
                return _FolderRequest()

        class _Service:
            def __init__(self) -> None:
                self.files_resource = _Files()

            def files(self) -> _Files:
                return self.files_resource

        service = _Service()
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._service = service

        result = await provider.list_folders(
            parent="root",
            page_token="page-1",
            drive_id="drive-1",
        )

        assert result == {
            "folders": [{"id": "folder-1", "name": "Folder One"}],
            "next_page_token": "next-folder-page",
        }
        assert service.files_resource.calls == [
            {
                "q": (
                    "mimeType = 'application/vnd.google-apps.folder' "
                    "and 'root' in parents and trashed = false"
                ),
                "pageSize": 100,
                "fields": "nextPageToken, files(id, name)",
                "orderBy": "name",
                "supportsAllDrives": True,
                "includeItemsFromAllDrives": True,
                "driveId": "drive-1",
                "corpora": "drive",
                "pageToken": "page-1",
            }
        ]

    @pytest.mark.asyncio
    async def test_list_shared_drives_returns_page_token(self):
        class _DrivesRequest:
            def execute(self) -> dict[str, Any]:
                return {
                    "drives": [{"id": "drive-1", "name": "Drive One"}],
                    "nextPageToken": "next-drive-page",
                }

        class _Drives:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            def list(self, **kwargs: Any) -> _DrivesRequest:
                self.calls.append(kwargs)
                return _DrivesRequest()

        class _Service:
            def __init__(self) -> None:
                self.drives_resource = _Drives()

            def drives(self) -> _Drives:
                return self.drives_resource

        service = _Service()
        provider = GoogleDriveStorageProvider.__new__(GoogleDriveStorageProvider)
        provider._service = service

        result = await provider.list_shared_drives(page_token="page-1")

        assert result == {
            "drives": [{"id": "drive-1", "name": "Drive One"}],
            "next_page_token": "next-drive-page",
        }
        assert service.drives_resource.calls == [
            {
                "pageSize": 100,
                "fields": "nextPageToken, drives(id, name)",
                "pageToken": "page-1",
            }
        ]
