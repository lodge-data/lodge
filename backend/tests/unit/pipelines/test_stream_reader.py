"""Tests for StreamReader and SyncResult."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Optional, cast

import pytest

from backend.core.connectors.runtime import StreamReader, SyncCancelledError, SyncResult
from backend.core.storage.base import FileInfo
from backend.models.connectors.configs import ConnectorConfig
from backend.tests.unit.pipelines.stream_reader_fakes import (
    _FakeConnector,
    _FakeFileStream,
    _FakeHandler,
    _FakeHandlerResult,
    _FakeOps,
    _FakeSource,
    _file,
    _session_factory,
)

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------
# SyncResult
# ---------------------------------------------------------------------


class TestSyncResult:
    def test_defaults_are_zero(self):
        r = SyncResult()
        assert r.files_found == 0
        assert r.processed == 0
        assert r.per_category == {}
        assert r.processed_document_ids == []

    def test_metrics_dict_shape(self):
        r = SyncResult(
            files_found=10,
            processed=7,
            skipped=2,
            failed=1,
            per_category={"documents": {"processed": 7, "skipped": 2, "failed": 1}},
        )
        metrics = r.metrics_dict()
        assert metrics["files_found"] == 10
        assert metrics["files_processed"] == 7
        assert metrics["files_skipped"] == 2
        assert metrics["files_skipped_bytes"] == 0
        assert metrics["files_failed"] == 1
        assert metrics["by_category"] == {
            "documents": {"processed": 7, "skipped": 2, "failed": 1},
        }

    def test_add_stream_sums_counts(self):
        a = SyncResult(
            files_found=5,
            processed=3,
            skipped=2,
            skipped_bytes=11,
            failed=0,
            per_category={"documents": {"processed": 3, "skipped": 2, "failed": 0}},
            skipped_bytes_by_category_reason={"documents": {"unchanged": 11}},
        )
        b = SyncResult(
            files_found=4,
            processed=1,
            skipped=1,
            skipped_bytes=13,
            failed=2,
            per_category={
                "documents": {"processed": 1, "skipped": 1, "failed": 2},
                "images": {"processed": 0, "skipped": 0, "failed": 0},
            },
            skipped_bytes_by_category_reason={"documents": {"category_off": 13}},
        )
        a.add_stream(b)
        assert a.files_found == 9
        assert a.processed == 4
        assert a.skipped == 3
        assert a.skipped_bytes == 24
        assert a.failed == 2
        assert a.per_category["documents"]["processed"] == 4
        assert a.per_category["documents"]["failed"] == 2
        assert "images" in a.per_category
        assert a.skipped_bytes_by_category_reason["documents"]["unchanged"] == 11
        assert a.skipped_bytes_by_category_reason["documents"]["category_off"] == 13

    def test_add_stream_concatenates_document_ids(self):
        id1 = uuid.uuid4()
        id2 = uuid.uuid4()
        a = SyncResult(processed_document_ids=[id1])
        b = SyncResult(processed_document_ids=[id2])
        a.add_stream(b)
        assert a.processed_document_ids == [id1, id2]


# ---------------------------------------------------------------------
# StreamReader — full loop behavior
# ---------------------------------------------------------------------


class TestStreamReaderLoop:
    def _make_reader(
        self,
        files: list[FileInfo],
        ingest_config: Optional[dict] = None,
        **reader_kwargs: Any,
    ) -> tuple[StreamReader, _FakeConnector, _FakeFileStream, _FakeSource]:
        project_id = uuid.uuid4()
        connector = _FakeConnector(
            project_id=project_id,
            config_json={"ingest": ingest_config or {"documents": "extract"}},
        )
        source = _FakeSource(credentials={}, config=connector.config_json, files=files)
        # `streams()` returns `list[Stream]`; we know the concrete type
        # here because `_FakeSource.streams` only ever instantiates
        # `_FakeFileStream`. Mypy doesn't, so narrow explicitly.
        stream = cast(_FakeFileStream, source.streams()[0])
        reader = StreamReader(
            source=source,
            # `_FakeConnector` and `_FakeSessionCM` are duck-typed
            # stand-ins. The reader only reads
            # `connector.project_id` / `connector.config_json` and
            # treats `session_factory()` as a context manager, which
            # both fakes satisfy. Cast so mypy stops asking for the
            # full SQLModel types.
            connector=cast(ConnectorConfig, connector),
            pipeline=None,
            session_factory=cast(Any, _session_factory),
            loop=None,
            **reader_kwargs,
        )
        return reader, connector, stream, source

    @pytest.mark.asyncio
    async def test_handler_success_is_counted_as_processed(self, monkeypatch: pytest.MonkeyPatch):
        doc_id = uuid.uuid4()
        handler = _FakeHandler(result=_FakeHandlerResult(status="processed", document_id=doc_id))
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        reader, _, stream, _ = self._make_reader(files=[_file("p1", "doc.txt", mime="text/plain")])
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.processed == 1
        assert result.skipped == 0
        assert result.failed == 0
        assert result.files_found == 1
        assert result.processed_document_ids == [doc_id]
        # Handler was called once with the expected file_info
        assert len(handler.calls) == 1
        assert handler.calls[0]["file_info"].path == "p1"

    @pytest.mark.asyncio
    async def test_listing_progress_reports_files_before_processing(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        handler = _FakeHandler(
            result=_FakeHandlerResult(status="processed", document_id=uuid.uuid4())
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )
        files = [
            _file("p1", "doc1.txt", mime="text/plain"),
            _file("p2", "doc2.txt", mime="text/plain"),
        ]
        listing_counts: list[int] = []
        reader, _, stream, _ = self._make_reader(
            files=files,
            on_listing_progress=lambda result: listing_counts.append(result.files_found),
        )
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert listing_counts == [1, 2]
        assert result.files_found == 2
        assert result.listing_complete is True
        assert result.processed == 2

    @pytest.mark.asyncio
    async def test_codex_connector_processes_documents_concurrently(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        active = 0
        maximum_active = 0

        class _ConcurrentHandler:
            async def handle(self, **_kwargs: Any) -> _FakeHandlerResult:
                nonlocal active, maximum_active
                active += 1
                maximum_active = max(maximum_active, active)
                await asyncio.sleep(0.01)
                active -= 1
                return _FakeHandlerResult(status="processed", document_id=uuid.uuid4())

        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): _ConcurrentHandler()},
        )
        files = [
            _file(f"p{index}", f"doc{index}.pdf", mime="application/pdf")
            for index in range(4)
        ]
        reader, connector, stream, _ = self._make_reader(files=files)
        connector.config_json = {
            "ingest": {"documents": "extract"},
            "document_extraction": {
                "engine": "codex_vision",
                "parallel_pages": 3,
            },
        }

        result = await reader.read_stream(stream, lambda _total: _FakeOps())

        assert result.processed == 4
        assert maximum_active == 3

    @pytest.mark.asyncio
    async def test_cancel_during_listing_prevents_processing(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        handler = _FakeHandler(
            result=_FakeHandlerResult(status="processed", document_id=uuid.uuid4())
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )
        files = [
            _file("p1", "doc1.txt", mime="text/plain"),
            _file("p2", "doc2.txt", mime="text/plain"),
        ]
        should_cancel = False

        def _on_listing_progress(_result: SyncResult) -> None:
            nonlocal should_cancel
            should_cancel = True

        reader, _, stream, _ = self._make_reader(
            files=files,
            should_cancel=lambda: should_cancel,
            on_listing_progress=_on_listing_progress,
        )
        fake_ops = _FakeOps()

        with pytest.raises(SyncCancelledError) as exc_info:
            await reader.read_stream(stream, lambda total: fake_ops)

        assert exc_info.value.processed_so_far == 0
        assert len(handler.calls) == 0
        assert fake_ops.metrics is None

    @pytest.mark.asyncio
    async def test_mode_off_skips_without_calling_handler(self, monkeypatch: pytest.MonkeyPatch):
        handler = _FakeHandler()
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        reader, _, stream, _ = self._make_reader(
            files=[_file("p1", "img.jpg", mime="image/jpeg")],
            # images are on by default, so the connector opts out explicitly
            ingest_config={"documents": "extract", "images": "off"},
        )
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.processed == 0
        assert result.skipped == 1
        assert result.skipped_bytes == 10
        assert result.skipped_bytes_by_category_reason["images"]["category_off"] == 10
        assert len(handler.calls) == 0
        # The decision was logged as category_off
        assert fake_ops.decisions[0][1] == "skipped"
        assert fake_ops.decisions[0][2] == {"category": "images", "reason": "category_off"}

    @pytest.mark.asyncio
    async def test_folder_override_controls_sync_mode(self, monkeypatch: pytest.MonkeyPatch):
        handler = _FakeHandler()
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )
        file = _file("p1", "doc.txt", mime="text/plain")
        file.folder_path = "Studies"
        reader, connector, stream, _ = self._make_reader(
            files=[file],
            ingest_config={"documents": "extract"},
        )
        connector.config_json = {
            "ingest": {"documents": "extract"},
            "ingest_overrides": {"folders": {"Studies": {"documents": "off"}}},
        }
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.processed == 0
        assert result.skipped == 1
        assert result.skipped_bytes_by_category_reason["documents"]["category_off"] == 10
        assert len(handler.calls) == 0
        assert fake_ops.decisions[0][2] == {
            "category": "documents",
            "reason": "category_off",
            "override": {"scope": "folder", "path": "Studies"},
        }

    @pytest.mark.asyncio
    async def test_source_override_wins_during_sync(self, monkeypatch: pytest.MonkeyPatch):
        handler = _FakeHandler(result=_FakeHandlerResult(status="processed"))
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )
        file = _file("p1", "doc.txt", mime="text/plain")
        file.folder_path = "Studies"
        reader, connector, stream, _ = self._make_reader(
            files=[file],
            ingest_config={"documents": "extract"},
        )
        connector.config_json = {
            "ingest": {"documents": "extract"},
            "ingest_overrides": {
                "folders": {"Studies": {"documents": "off"}},
                "sources": {"p1": {"documents": "extract"}},
            },
        }
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.processed == 1
        assert result.skipped == 0
        assert len(handler.calls) == 1
        assert fake_ops.decisions[0][2]["override"] == {"scope": "source", "path": "p1"}

    @pytest.mark.asyncio
    async def test_handler_crash_is_counted_as_failed(self, monkeypatch: pytest.MonkeyPatch):
        handler = _FakeHandler(raises=RuntimeError("boom"))
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        reader, _, stream, _ = self._make_reader(files=[_file("p1", "a.txt")])
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.failed == 1
        assert result.processed == 0
        assert len(result.errors) == 1
        assert "RuntimeError" in result.errors[0]
        # An error log_error entry should have been recorded
        assert len(fake_ops.errors) == 1
        assert "boom" in fake_ops.errors[0][1]

    @pytest.mark.asyncio
    async def test_drive_selection_failure_shows_actionable_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from backend.core.connectors.providers.google_drive.download import DriveSelectionError

        handler = _FakeHandler(
            raises=DriveSelectionError("The selected Drive folder is unavailable")
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )
        reader, _, stream, _ = self._make_reader(files=[_file("p1", "a.txt")])
        result = await reader.read_stream(stream, lambda _total: _FakeOps())
        assert result.errors == ["a.txt: The selected Drive folder is unavailable"]

    @pytest.mark.asyncio
    async def test_handler_returns_failed_is_counted_as_failed(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        handler = _FakeHandler(
            result=_FakeHandlerResult(status="failed", error="extraction rejected")
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        reader, _, stream, _ = self._make_reader(files=[_file("p1", "a.txt")])
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.failed == 1
        assert "extraction rejected" in result.errors[0]

    @pytest.mark.asyncio
    async def test_handler_returns_skipped_is_counted_as_skipped(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        handler = _FakeHandler(result=_FakeHandlerResult(status="skipped"))
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        reader, _, stream, _ = self._make_reader(files=[_file("p1", "a.txt")])
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.skipped == 1
        assert result.skipped_bytes == 10
        assert result.skipped_bytes_by_category_reason["documents"]["handler_skipped"] == 10

    @pytest.mark.asyncio
    async def test_checkpoint_and_progress_called_for_every_file(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        handler = _FakeHandler(result=_FakeHandlerResult(status="processed"))
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        reader, _, stream, _ = self._make_reader(files=[_file("p1", "a.txt"), _file("p2", "b.txt")])
        fake_ops = _FakeOps()

        await reader.read_stream(stream, lambda total: fake_ops)

        assert fake_ops.checkpoints == [1, 2]
        assert len(fake_ops.progress_updates) == 2
        # The final metrics update should reflect the totals
        assert fake_ops.metrics is not None
        assert fake_ops.metrics["files_processed"] == 2

    @pytest.mark.asyncio
    async def test_start_index_skips_already_processed_files(self, monkeypatch: pytest.MonkeyPatch):
        """PipelineOps.start_index > 0 means resume from a checkpoint.

        The reader must skip files before start_index without calling
        their handlers or updating counters.
        """
        handler = _FakeHandler(result=_FakeHandlerResult(status="processed"))
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        reader, _, stream, _ = self._make_reader(
            files=[
                _file("p1", "a.txt"),
                _file("p2", "b.txt"),
                _file("p3", "c.txt"),
            ]
        )
        fake_ops = _FakeOps(start_index=2)  # resume from 3rd file

        result = await reader.read_stream(stream, lambda total: fake_ops)

        # Only the third file was processed; the first two were skipped.
        assert result.processed == 1
        assert len(handler.calls) == 1
        assert handler.calls[0]["file_info"].path == "p3"

    @pytest.mark.asyncio
    async def test_empty_stream_yields_zero_counts(self, monkeypatch: pytest.MonkeyPatch):
        reader, _, stream, _ = self._make_reader(files=[])
        fake_ops = _FakeOps()

        result = await reader.read_stream(stream, lambda total: fake_ops)

        assert result.files_found == 0
        assert result.processed == 0
        assert result.skipped == 0
        assert result.failed == 0
        assert fake_ops.metrics is not None
        assert fake_ops.metrics["files_found"] == 0

    @pytest.mark.asyncio
    async def test_should_cancel_stops_at_file_boundary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A truthy should_cancel callback raises SyncCancelledError before
        the next file is dispatched. We assert: (1) the exception type,
        (2) progress before the cancel is preserved in the result, (3) ops
        receives the final metrics so the partial counts are durable.
        """
        from backend.core.connectors.runtime import SyncCancelledError

        handler = _FakeHandler(
            result=_FakeHandlerResult(status="processed", document_id=uuid.uuid4())
        )
        monkeypatch.setattr(
            "backend.core.ingestion.handlers.HANDLERS",
            {("documents", "extract"): handler},
        )

        def should_cancel() -> bool:
            return len(handler.calls) >= 1

        files = [
            _file("p1", "doc1.txt", mime="text/plain"),
            _file("p2", "doc2.txt", mime="text/plain"),
            _file("p3", "doc3.txt", mime="text/plain"),
        ]
        project_id = uuid.uuid4()
        connector = _FakeConnector(
            project_id=project_id, config_json={"ingest": {"documents": "extract"}}
        )
        source = _FakeSource(credentials={}, config=connector.config_json, files=files)
        stream = cast(_FakeFileStream, source.streams()[0])
        reader = StreamReader(
            source=source,
            connector=cast(ConnectorConfig, connector),
            pipeline=None,
            session_factory=cast(Any, _session_factory),
            loop=None,
            should_cancel=should_cancel,
        )
        fake_ops = _FakeOps()

        with pytest.raises(SyncCancelledError) as exc_info:
            await reader.read_stream(stream, lambda total: fake_ops)

        # First file processed, then cancellation observed before second.
        assert len(handler.calls) == 1
        assert handler.calls[0]["file_info"].path == "p1"
        # Partial counts are durable via update_metrics before the raise.
        assert fake_ops.metrics is not None
        assert fake_ops.metrics["files_processed"] == 1
        # Exception carries the count so the worker can log it.
        assert exc_info.value.processed_so_far == 1
