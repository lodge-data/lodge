"""Existing document index tests for connector preview dedup helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from backend.core.connectors.preview import build_existing_doc_index
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset

pytestmark = pytest.mark.unit


class TestExistingDocIndex:
    def test_content_path_fallback_is_scoped_to_connector(self):
        connector_id = uuid.uuid4()
        other_connector_id = uuid.uuid4()
        project_id = uuid.uuid4()
        same_connector_doc = Document(
            title="report.pdf",
            source_path="old-id",
            project_id=project_id,
            content_hash="sha256-provider",
            processing_status="complete",
            connector_config_id=connector_id,
            extra_metadata={
                "md5": "provider-md5",
                "provider_ancestry": [{"id": "folder-1", "name": "Studies"}],
            },
        )
        other_connector_doc = Document(
            title="other.pdf",
            source_path="other-id",
            project_id=project_id,
            content_hash="sha256-other",
            processing_status="complete",
            connector_config_id=other_connector_id,
            extra_metadata={
                "md5": "provider-md5",
                "provider_ancestry": [{"id": "folder-1", "name": "Studies"}],
            },
        )

        class _Result:
            def all(self):
                return [same_connector_doc, other_connector_doc]

        class _Session:
            def exec(self, _stmt):
                return _Result()

        index = build_existing_doc_index(_Session(), project_id, connector_id)  # type: ignore[arg-type]

        assert "old-id" in index["by_source_path"]
        assert "other-id" in index["by_source_path"]
        assert ("provider-md5", "folder-1/report.pdf") in index["by_content_path"]
        assert ("provider-md5", "folder-1/other.pdf") not in index["by_content_path"]

    def test_connector_file_assets_are_indexed_by_source_path(self):
        connector_id = uuid.uuid4()
        project_id = uuid.uuid4()
        file_asset = FileAsset(
            id=uuid.uuid4(),
            name="crawl.jsonl.gz",
            filename="crawl.jsonl.gz",
            project_id=project_id,
            content_type="application/octet-stream",
            size_bytes=1024,
            blob_key="files/project/crawl.bin",
            content_hash="sha256-crawl",
            extra_metadata={
                "connector_config_id": str(connector_id),
                "source_path": "web-corpus/crawl.jsonl.gz",
                "source_id": "web-corpus/crawl.jsonl.gz",
                "folder_path": "web-corpus",
            },
        )

        class _Result:
            def __init__(self, rows):
                self._rows = rows

            def all(self):
                return self._rows

        class _Session:
            def __init__(self) -> None:
                self.calls = 0

            def exec(self, _stmt):
                self.calls += 1
                return _Result([] if self.calls == 1 else [file_asset])

        index = build_existing_doc_index(_Session(), project_id, connector_id)  # type: ignore[arg-type]

        existing = index["by_source_path"]["web-corpus/crawl.jsonl.gz"]
        assert existing["asset_kind"] == "file"
        assert existing["status"] == "complete"
        assert existing["content_hash"] == "sha256-crawl"


def test_deleted_and_archived_documents_are_not_treated_as_synced():
    project_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    deleted = Document(
        title="memo.pdf",
        source_path="deleted-id",
        project_id=project_id,
        content_hash="sha256-a",
        processing_status="complete",
        deleted_at=now,
    )
    archived = Document(
        title="itinerary.pdf",
        source_path="archived-id",
        project_id=project_id,
        content_hash="sha256-b",
        processing_status="complete",
        archived_at=now,
    )
    live = Document(
        title="booking.pdf",
        source_path="live-id",
        project_id=project_id,
        content_hash="sha256-c",
        processing_status="complete",
    )

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _Session:
        calls = 0

        def exec(self, _stmt):
            self.calls += 1
            return _Result([deleted, archived, live] if self.calls == 1 else [])

    index = build_existing_doc_index(_Session(), project_id)  # type: ignore[arg-type]

    assert set(index["by_source_path"]) == {"live-id"}
