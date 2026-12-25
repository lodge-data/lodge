"""Tests for Google Drive source stream records and registration."""

from __future__ import annotations

import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.base import StreamRecord, SyncMode
from backend.core.connectors.sources.google_drive import (
    GoogleDriveFilesStream,
    GoogleDriveSource,
)
from backend.tests.unit.misc.google_drive_source_adapter_test_helpers import (
    FakeDriveProvider,
    StreamingFakeDriveProvider,
    fake_file,
)

pytestmark = pytest.mark.unit


class TestRegistryRegistration:
    def test_google_drive_is_registered_on_import(self):
        assert "google_drive" in SourceRegistry.list_types()
        cls = SourceRegistry.get("google_drive")
        assert cls is GoogleDriveSource


class TestGoogleDriveFilesStream:
    @pytest.mark.asyncio
    async def test_yields_stream_records_for_each_file(self):
        files = [fake_file("id-1", "a.txt"), fake_file("id-2", "b.pdf")]
        provider = FakeDriveProvider(files)
        stream = GoogleDriveFilesStream(provider)

        records = [r async for r in stream.read_records(SyncMode.FULL_REFRESH, None)]

        assert len(records) == 2
        assert all(isinstance(r, StreamRecord) for r in records)
        assert provider.list_calls == 1

    @pytest.mark.asyncio
    async def test_prefers_streaming_provider_iterator(self):
        files = [fake_file("id-1", "a.txt"), fake_file("id-2", "b.pdf")]
        provider = StreamingFakeDriveProvider(files)
        stream = GoogleDriveFilesStream(provider)

        records = [r async for r in stream.read_records(SyncMode.FULL_REFRESH, None)]

        assert [record.file_info for record in records] == files
        assert provider.iter_calls == 1
        assert provider.list_calls == 0

    @pytest.mark.asyncio
    async def test_file_info_is_preserved_by_reference(self):
        """Critical: the worker uses file_info.path as the dedup key.

        Any transformation that creates new FileInfo objects would
        break identity-based comparisons the handler chain might rely
        on downstream.
        """
        files = [fake_file("drive-id-abc")]
        stream = GoogleDriveFilesStream(FakeDriveProvider(files))

        records = [r async for r in stream.read_records(SyncMode.FULL_REFRESH, None)]

        assert records[0].file_info is files[0]

    @pytest.mark.asyncio
    async def test_data_mirrors_file_info_fields(self):
        file_info = fake_file("drive-id-abc", "report.pdf")
        file_info.folder_path = "Studies/Interviews"
        file_info.provider_ancestry = [
            {"id": "folder-1", "name": "Studies"},
            {"id": "folder-2", "name": "Interviews"},
        ]
        files = [file_info]
        stream = GoogleDriveFilesStream(FakeDriveProvider(files))

        records = [r async for r in stream.read_records(SyncMode.FULL_REFRESH, None)]

        assert records[0].data["path"] == "drive-id-abc"
        assert records[0].data["name"] == "report.pdf"
        assert records[0].data["mime_type"] == "text/plain"
        assert records[0].data["folder_path"] == "Studies/Interviews"
        assert records[0].data["provider_ancestry"] == [
            {"id": "folder-1", "name": "Studies"},
            {"id": "folder-2", "name": "Interviews"},
        ]

    @pytest.mark.asyncio
    async def test_empty_drive_yields_nothing(self):
        stream = GoogleDriveFilesStream(FakeDriveProvider([]))
        records = [r async for r in stream.read_records(SyncMode.FULL_REFRESH, None)]
        assert records == []

    @pytest.mark.asyncio
    async def test_sync_mode_and_state_are_ignored(self):
        """Drive is always full-refresh; INCREMENTAL must also work."""
        files = [fake_file("x")]
        stream = GoogleDriveFilesStream(FakeDriveProvider(files))

        incremental = [
            r async for r in stream.read_records(SyncMode.INCREMENTAL, {"cursor": "ignored"})
        ]
        assert len(incremental) == 1
