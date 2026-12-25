"""Tests for connector file metadata passed into ingestion handlers."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import pytest

from backend.core.ingestion.handlers import (
    DocumentTextHandler,
    GenericFileAssetHandler,
    StructuredTableHandler,
    _table_source_path,
)
from backend.core.ingestion.structured_tables import ParsedTable
from backend.core.storage.base import FileInfo
from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_locators import validate_asset_locator

pytestmark = pytest.mark.unit


@dataclass
class _FakeProcessResult:
    status: str = "processed"
    document_id: uuid.UUID = field(default_factory=uuid.uuid4)
    error: str | None = None


class _FakeProvider:
    async def read_file(self, path: str) -> bytes:
        assert path == "provider-file-id"
        return b"document body"


class _FakePipeline:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.object_storage: _FakeObjectStorage | None = None

    async def process_file(self, **kwargs) -> _FakeProcessResult:
        self.calls.append(kwargs)
        return _FakeProcessResult()


class _FakeObjectStorage:
    def __init__(self) -> None:
        self.puts: list[tuple[str, bytes, str | None]] = []

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        self.puts.append((key, data, content_type))


class _FakeConnector:
    def __init__(self) -> None:
        self.id = uuid.uuid4()
        self.project_id = uuid.uuid4()
        self.tenant_id = None
        self.config_json: dict[str, Any] = {}


def _session_factory() -> Any:
    raise AssertionError("DocumentTextHandler should not open sessions directly")


class TestConnectorFileMetadata:
    @pytest.mark.asyncio
    async def test_document_handler_passes_folder_metadata_to_pipeline(self) -> None:
        pipeline = _FakePipeline()
        connector = _FakeConnector()
        file_info = FileInfo(
            path="provider-file-id",
            name="Transcript.txt",
            size=42,
            modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
            mime_type="text/plain",
            content_hash="provider-md5",
            folder_path="Studies/Interviews",
            provider_ancestry=[
                {"id": "folder-1", "name": "Studies"},
                {"id": "folder-2", "name": "Interviews"},
            ],
        )

        result = await DocumentTextHandler().handle(
            file_info=file_info,
            provider=_FakeProvider(),  # type: ignore[arg-type]
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        assert result.status == "processed"
        assert len(pipeline.calls) == 1
        metadata = pipeline.calls[0]["extra_metadata"]
        assert metadata["source_id"] == "provider-file-id"
        assert metadata["size_bytes"] == 42
        assert metadata["md5"] == "provider-md5"
        assert metadata["folder_path"] == "Studies/Interviews"
        assert metadata["provider_ancestry"] == [
            {"id": "folder-1", "name": "Studies"},
            {"id": "folder-2", "name": "Interviews"},
        ]

    @pytest.mark.asyncio
    async def test_document_handler_passes_visual_extraction_controls(self) -> None:
        pipeline = _FakePipeline()
        connector = _FakeConnector()
        connector.config_json = {
            "document_extraction": {
                "engine": "codex_vision",
                "verification": "all",
                "detail": "original",
                "dpi": 300,
            }
        }

        def cancel() -> bool:
            return False

        def progress(_event: dict[str, Any]) -> None:
            return None

        await DocumentTextHandler().handle(
            file_info=FileInfo(
                path="provider-file-id",
                name="scan.pdf",
                size=42,
                modified_at=datetime(2026, 7, 20, tzinfo=timezone.utc),
                mime_type="application/pdf",
            ),
            provider=_FakeProvider(),  # type: ignore[arg-type]
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
            should_cancel=cancel,
            on_extraction_progress=progress,
        )

        assert (
            pipeline.calls[0]["document_extraction"] == connector.config_json["document_extraction"]
        )
        assert pipeline.calls[0]["should_cancel"] is cancel
        assert pipeline.calls[0]["on_extraction_progress"] is progress

    @pytest.mark.asyncio
    async def test_generic_file_handler_stores_connector_blob_as_file_asset(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        connector = _FakeConnector()
        file_asset = FileAsset(
            id=uuid.uuid4(),
            name="crawl.jsonl.gz",
            filename="crawl.jsonl.gz",
            project_id=connector.project_id,
            content_type="application/octet-stream",
            size_bytes=18,
            blob_key="files/project/crawl.bin",
            extra_metadata={},
        )
        created: dict[str, Any] = {}

        class _FakeSession:
            def __enter__(self) -> "_FakeSession":
                return self

            def __exit__(self, exc_type, exc_val, exc_tb) -> None:
                return None

            def exec(self, _stmt: Any) -> Any:
                class _Result:
                    def all(self) -> list[Any]:
                        return []

                return _Result()

            def commit(self) -> None:
                return None

        class _FakeGenericProvider:
            async def read_file(self, path: str) -> bytes:
                assert path == "s3/prefix/crawl.jsonl.gz"
                return b"\x1f\x8bjsonl gz payload"

        def fake_create_file_asset(_session: Any, **kwargs: Any) -> FileAsset:
            created.update(kwargs)
            return file_asset

        monkeypatch.setattr(
            "backend.core.ingestion.handlers.upsert_connector_file",
            fake_create_file_asset,
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.emit_connector_output_lineage",
            lambda *_args, **_kwargs: None,
        )

        file_info = FileInfo(
            path="s3/prefix/crawl.jsonl.gz",
            name="crawl.jsonl.gz",
            size=18,
            modified_at=datetime(2026, 6, 26, tzinfo=timezone.utc),
            mime_type="application/octet-stream",
            content_hash="s3-etag",
            folder_path="s3/prefix",
        )

        result = await GenericFileAssetHandler().handle(
            file_info=file_info,
            provider=_FakeGenericProvider(),  # type: ignore[arg-type]
            connector=connector,  # type: ignore[arg-type]
            pipeline=_FakePipeline(),
            session_factory=lambda: _FakeSession(),
        )

        assert result.status == "processed"
        assert result.file_id == file_asset.id
        assert created["data"] == b"\x1f\x8bjsonl gz payload"
        assert created["filename"] == "crawl.jsonl.gz"
        metadata = created["metadata"]
        assert metadata["source"] == "connector_file_asset"
        assert metadata["source_path"] == "s3/prefix/crawl.jsonl.gz"
        assert metadata["source_id"] == "s3/prefix/crawl.jsonl.gz"
        assert metadata["connector_config_id"] == str(connector.id)
        assert metadata["provider_content_hash"] == "s3-etag"
        assert metadata["registered_without_download"] is False
        assert metadata["stored_as_generic_file"] is True

    @pytest.mark.asyncio
    async def test_structured_handler_links_workbook_tabs_to_one_file(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        connector = _FakeConnector()
        file_asset = FileAsset(
            id=uuid.uuid4(),
            name="Workbook.xlsx",
            filename="Workbook.xlsx",
            project_id=connector.project_id,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            size_bytes=42,
            blob_key="files/project/workbook.bin",
            extra_metadata={},
        )
        created: list[dict[str, Any]] = []
        storage = _FakeObjectStorage()

        class _FakeSession:
            def __enter__(self) -> "_FakeSession":
                return self

            def __exit__(self, exc_type, exc_val, exc_tb) -> None:
                return None

            def add(self, _value: Any) -> None:
                return None

            def commit(self) -> None:
                return None

            def rollback(self) -> None:
                return None

            def get(self, _model: Any, _id: uuid.UUID) -> FileAsset:
                return file_asset

        class _FakeWorkbookProvider:
            async def read_file(self, path: str) -> bytes:
                assert path == "provider-workbook-id"
                return b"workbook-bytes"

        def fake_create_file_asset(_session: Any, **kwargs: Any) -> FileAsset:
            assert kwargs["metadata"]["structured_group"]["kind"] == "workbook"
            return file_asset

        def fake_parse_file_tables(_data: bytes, filename: str) -> list[ParsedTable]:
            assert filename == "Workbook.xlsx"
            return [
                ParsedTable(
                    dataframe=pd.DataFrame({"participant_id": [1, 2]}),
                    display_name="Workbook - Participants",
                    source_filename="Workbook.xlsx#Participants",
                    source_path_suffix="sheet=Participants",
                    sheet_name="Participants",
                    sheet_index=0,
                    table_index=0,
                    table_count=2,
                ),
                ParsedTable(
                    dataframe=pd.DataFrame({"code": ["A"]}),
                    display_name="Workbook - Codes",
                    source_filename="Workbook.xlsx#Codes",
                    source_path_suffix="sheet=Codes",
                    sheet_name="Codes",
                    sheet_index=1,
                    table_index=1,
                    table_count=2,
                ),
            ]

        def fake_create_table_from_dataframe(**kwargs: Any) -> DataTable:
            created.append(kwargs)
            return DataTable(
                id=uuid.uuid4(),
                project_id=kwargs["project_id"],
                display_name=kwargs["display_name"],
                pg_table_name=f"data_{len(created)}",
                columns=[{"name": column, "type": "TEXT"} for column in kwargs["df"].columns],
                row_count=len(kwargs["df"]),
                source_filename=kwargs["source_filename"],
                connector_config_id=kwargs["connector_config_id"],
                source_path=kwargs["source_path"],
                document_id=kwargs.get("document_id"),
            )

        monkeypatch.setattr(
            "backend.core.ingestion.handlers.upsert_connector_file",
            fake_create_file_asset,
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.emit_connector_output_lineage",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            "backend.core.ingestion.structured_tables.parse_file_tables",
            fake_parse_file_tables,
        )
        monkeypatch.setattr(
            "backend.core.tables.ingestion.core.create_table_from_dataframe",
            fake_create_table_from_dataframe,
        )
        recorded_edges: list[dict[str, Any]] = []

        def fake_record_edge(_session: Any, **kwargs: Any) -> None:
            validate_asset_locator(kwargs["upstream_kind"], kwargs["locator"])
            validate_asset_locator(kwargs["downstream_kind"], kwargs["downstream_locator"])
            recorded_edges.append(kwargs)

        monkeypatch.setattr("backend.core.ingestion.handlers.record_edge", fake_record_edge)

        file_info = FileInfo(
            path="provider-workbook-id",
            name="Workbook.xlsx",
            size=42,
            modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            structured_group={
                "kind": "workbook",
                "key": "workbook:provider-workbook-id",
                "label": "Workbook.xlsx",
            },
        )

        result = await StructuredTableHandler().handle(
            file_info=file_info,
            provider=_FakeWorkbookProvider(),  # type: ignore[arg-type]
            connector=connector,  # type: ignore[arg-type]
            pipeline=type("_Pipeline", (), {"object_storage": storage})(),
            session_factory=lambda: _FakeSession(),
        )

        assert result.status == "processed"
        assert result.file_id == file_asset.id
        assert result.document_id is None
        assert [call["source_path"] for call in created] == [
            "provider-workbook-id#sheet=Participants",
            "provider-workbook-id#sheet=Codes",
        ]
        assert {call.get("document_id") for call in created} == {None}
        assert storage.puts == []
        assert [edge["downstream_kind"] for edge in recorded_edges] == ["datatable", "datatable"]
        assert [edge["upstream_kind"] for edge in recorded_edges] == ["file", "file"]
        assert recorded_edges[0]["edge_type"] == "produces"
        assert recorded_edges[0]["edge_metadata"]["sheet_name"] == "Participants"
        assert recorded_edges[0]["edge_metadata"]["sheet_index"] == 0
        assert recorded_edges[0]["locator"]["sheet_index"] == 0
        assert file_asset.extra_metadata["structured_table_count"] == 2
        synced_at = datetime.fromisoformat(file_asset.extra_metadata["structured_tables_synced_at"])
        assert synced_at.tzinfo is not None
        assert synced_at > file_info.modified_at
        assert file_asset.extra_metadata["structured_tables"][0]["sheet_name"] == "Participants"
        assert file_asset.extra_metadata["structured_tables"][0]["sheet_index"] == 0

    @pytest.mark.asyncio
    async def test_structured_handler_keeps_blob_when_parse_fails(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        connector = _FakeConnector()
        file_asset = FileAsset(
            id=uuid.uuid4(),
            name="Broken.xlsx",
            filename="Broken.xlsx",
            project_id=connector.project_id,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            size_bytes=42,
            blob_key="files/project/broken.bin",
        )
        storage = _FakeObjectStorage()
        commits = 0

        class _FakeSession:
            def __enter__(self) -> "_FakeSession":
                return self

            def __exit__(self, exc_type, exc_val, exc_tb) -> None:
                return None

            def add(self, _value: Any) -> None:
                return None

            def commit(self) -> None:
                nonlocal commits
                commits += 1

            def rollback(self) -> None:
                return None

            def get(self, _model: Any, _id: uuid.UUID) -> FileAsset:
                return file_asset

        class _FakeWorkbookProvider:
            async def read_file(self, path: str) -> bytes:
                assert path == "provider-broken-id"
                return b"broken-workbook-bytes"

        def fake_create_file_asset(_session: Any, **_kwargs: Any) -> FileAsset:
            return file_asset

        def fake_parse_file_tables(_data: bytes, _filename: str) -> list[ParsedTable]:
            raise ValueError("cell payload omitted from persisted status")

        monkeypatch.setattr(
            "backend.core.ingestion.handlers.upsert_connector_file",
            fake_create_file_asset,
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.emit_connector_output_lineage",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            "backend.core.ingestion.structured_tables.parse_file_tables",
            fake_parse_file_tables,
        )

        file_info = FileInfo(
            path="provider-broken-id",
            name="Broken.xlsx",
            size=42,
            modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        result = await StructuredTableHandler().handle(
            file_info=file_info,
            provider=_FakeWorkbookProvider(),  # type: ignore[arg-type]
            connector=connector,  # type: ignore[arg-type]
            pipeline=type("_Pipeline", (), {"object_storage": storage})(),
            session_factory=lambda: _FakeSession(),
        )

        assert result.status == "failed"
        assert result.file_id == file_asset.id
        assert result.document_id is None
        assert result.error == "parse: ValueError"
        assert "structured_tables_synced_at" not in (file_asset.extra_metadata or {})
        assert storage.puts == []
        assert commits >= 1

    def test_table_source_path_is_bounded_for_long_sheet_names(self) -> None:
        source_path = _table_source_path("source-" + ("a" * 2100), "sheet=" + ("b" * 2100))

        assert len(source_path) <= 2048
        assert source_path.count("#") == 2
