from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import cast

import pytest

from backend.core.connectors.runtime import StreamReader
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.tests.unit.pipelines.stream_reader_fakes import (
    _DocSessionCM,
    _FakeConnector,
    _FakeFileStream,
    _FakeHandler,
    _FakeHandlerResult,
    _FakeOps,
    _FakeSource,
    _file,
)

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_full_listing_reconciles_renames_moves_and_deletes(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("backend.core.ingestion.handlers.HANDLERS", {})
    project_id = uuid.uuid4()
    connector = _FakeConnector(project_id=project_id)
    provider_changed = Document(
        project_id=project_id,
        connector_config_id=connector.id,
        title="report.pdf",
        source_path="old-provider-id",
        content_hash="stored-sha256",
        processing_status="complete",
        updated_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        extra_metadata={
            "md5": "provider-md5",
            "provider_ancestry": [{"id": "folder-1", "name": "Studies"}],
        },
    )
    renamed_moved = Document(
        project_id=project_id,
        connector_config_id=connector.id,
        title="old-name.pdf",
        source_path="stable-id",
        content_hash="stored-sha256-2",
        processing_status="complete",
        updated_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        extra_metadata={
            "md5": "provider-md5-2",
            "folder_path": "Old",
            "provider_ancestry": [{"id": "old-folder", "name": "Old"}],
        },
    )
    missing = Document(
        project_id=project_id,
        connector_config_id=connector.id,
        title="missing.pdf",
        source_path="missing-id",
        content_hash="stored-sha256-3",
        processing_status="complete",
    )
    other_connector_doc = Document(
        project_id=project_id,
        connector_config_id=uuid.uuid4(),
        title="other.pdf",
        source_path="other-id",
        content_hash="stored-sha256-4",
        processing_status="complete",
    )
    session_cm = _DocSessionCM([provider_changed, renamed_moved, missing, other_connector_doc])

    new_id_file = _file("new-provider-id", "report.pdf", mime="application/pdf")
    new_id_file.content_hash = "provider-md5"
    new_id_file.provider_ancestry = [{"id": "folder-1", "name": "Studies"}]
    moved_file = _file("stable-id", "new-name.pdf", mime="application/pdf")
    moved_file.content_hash = "provider-md5-2"
    moved_file.folder_path = "New"
    moved_file.provider_ancestry = [{"id": "new-folder", "name": "New"}]
    source = _FakeSource(credentials={}, config=connector.config_json, files=[])
    reader = StreamReader(
        source=source,
        connector=cast(ConnectorConfig, connector),
        pipeline=None,
        session_factory=lambda: session_cm,
        loop=None,
    )
    stream = _FakeFileStream([new_id_file, moved_file])
    fake_ops = _FakeOps()

    result = await reader.read_stream(stream, lambda total: fake_ops)

    assert result.skipped == 2
    assert result.reconciliation == {
        "metadata_updated": 2,
        "renamed": 1,
        "moved": 1,
        "provider_id_changed": 1,
        "archived_missing": 1,
    }
    assert provider_changed.source_path == "new-provider-id"
    assert renamed_moved.title == "new-name.pdf"
    assert renamed_moved.extra_metadata["folder_path"] == "New"
    assert missing.archived_at is not None
    assert other_connector_doc.archived_at is None


@pytest.mark.asyncio
async def test_full_listing_hands_an_archived_source_back_to_ingestion(
    monkeypatch: pytest.MonkeyPatch,
):
    """A document archived in Lodge counts as unsynced: ingestion brings it back."""
    document_id = uuid.uuid4()
    handler = _FakeHandler(result=_FakeHandlerResult(status="processed", document_id=document_id))
    monkeypatch.setattr(
        "backend.core.ingestion.handlers.HANDLERS", {("documents", "extract"): handler}
    )
    project_id = uuid.uuid4()
    connector = _FakeConnector(project_id=project_id)
    archived_at = datetime(2026, 3, 30, tzinfo=timezone.utc)
    archived_doc = Document(
        project_id=project_id,
        connector_config_id=connector.id,
        title="field-notes.pdf",
        source_path="stable-provider-id",
        content_hash="stored-sha256",
        processing_status="complete",
        archived_at=archived_at,
        updated_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        extra_metadata={
            "source_id": "stable-provider-id",
            "md5": "provider-md5",
            "folder_path": "Studies/Field Notes",
            "provider_ancestry": [
                {"id": "studies", "name": "Studies"},
                {"id": "field-notes", "name": "Field Notes"},
            ],
        },
    )
    session_cm = _DocSessionCM([archived_doc])
    file_info = _file("stable-provider-id", "field-notes.pdf", mime="application/pdf")
    file_info.content_hash = "provider-md5"
    file_info.folder_path = "Studies/Field Notes"
    file_info.provider_ancestry = [
        {"id": "studies", "name": "Studies"},
        {"id": "field-notes", "name": "Field Notes"},
    ]
    source = _FakeSource(credentials={}, config=connector.config_json, files=[])
    reader = StreamReader(
        source=source,
        connector=cast(ConnectorConfig, connector),
        pipeline=None,
        session_factory=lambda: session_cm,
        loop=None,
    )
    stream = _FakeFileStream([file_info])
    fake_ops = _FakeOps()

    result = await reader.read_stream(stream, lambda total: fake_ops)

    assert result.processed == 1
    assert result.skipped == 0
    assert result.processed_document_ids == [document_id]
    assert [call["file_info"].path for call in handler.calls] == ["stable-provider-id"]
    assert result.reconciliation == {}
    assert session_cm.commits == 0


@pytest.mark.asyncio
async def test_a_listing_that_skipped_a_chosen_folder_archives_nothing(
    monkeypatch: pytest.MonkeyPatch,
):
    """A document missing from a listing that skipped a folder may live in that
    folder, which is only unreadable for now. It must not be archived."""
    monkeypatch.setattr("backend.core.ingestion.handlers.HANDLERS", {})
    project_id = uuid.uuid4()
    connector = _FakeConnector(project_id=project_id)
    in_skipped_folder = Document(
        project_id=project_id,
        connector_config_id=connector.id,
        title="minutes.pdf",
        source_path="unreadable-for-now",
        content_hash="stored-sha256",
        processing_status="complete",
    )
    session_cm = _DocSessionCM([in_skipped_folder])
    source = _FakeSource(credentials={}, config=connector.config_json, files=[])
    source.skipped_items.add("Google Drive folder", "folder-2", "Share it again.")
    reader = StreamReader(
        source=source,
        connector=cast(ConnectorConfig, connector),
        pipeline=None,
        session_factory=lambda: session_cm,
        loop=None,
    )

    result = await reader.read_stream(_FakeFileStream([]), lambda total: _FakeOps())

    assert in_skipped_folder.archived_at is None
    assert result.reconciliation == {"archive_held_for_skipped_items": 1}
