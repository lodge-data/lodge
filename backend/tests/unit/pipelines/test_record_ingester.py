"""Tests for record_ingester.ingest_record.

The ingester takes a dict-payload StreamRecord (from Postgres or a
future API source) and turns it into a Document via the existing
text-extraction pipeline. Tests use a fake pipeline to verify the
conversion: source_path construction, JSON serialization, and the
HandlerResult-shaped return contract.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, AsyncIterator, ClassVar, Optional

import pytest

from backend.core.connectors.ingesters.record_ingester import (
    RecordIngestResult,
    ingest_record,
)
from backend.core.connectors.sources.base import (
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)

pytestmark = pytest.mark.unit


@dataclass
class _FakePipelineResult:
    status: str
    document_id: Optional[uuid.UUID] = None
    error: Optional[str] = None


class _FakePipeline:
    """Capture the process_file arguments for assertions."""

    def __init__(self, result: Any = None, raises: Optional[Exception] = None) -> None:
        self._result = result or _FakePipelineResult(status="processed", document_id=uuid.uuid4())
        self._raises = raises
        self.calls: list[dict] = []

    async def process_file(self, **kwargs) -> Any:
        self.calls.append(kwargs)
        if self._raises is not None:
            raise self._raises
        return self._result


class _FakeStream(Stream):
    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, name: str, primary_key: Any) -> None:
        self.name = name  # type: ignore[misc]
        self.primary_key = primary_key  # type: ignore[misc]
        self.cursor_field = "updated_at"  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        if False:  # pragma: no cover — unused in these tests
            yield StreamRecord(data={})


class _FakeConnector:
    def __init__(self, connector_id: uuid.UUID, project_id: uuid.UUID) -> None:
        self.id = connector_id
        self.project_id = project_id


def _session_factory() -> Any:
    """Placeholder — the ingester never touches the session directly."""

    class _FakeCM:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            return None

    return _FakeCM()


class TestSourcePathConstruction:
    @pytest.mark.asyncio
    async def test_source_path_embeds_connector_stream_and_pk(self):
        pipeline = _FakePipeline()
        stream = _FakeStream("users", primary_key="id")
        connector_id = uuid.uuid4()
        project_id = uuid.uuid4()
        connector = _FakeConnector(connector_id, project_id)
        record = StreamRecord(
            data={"id": 42, "name": "Alice", "updated_at": "2026-04-01T00:00:00Z"},
        )

        result = await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        assert result.status == "processed"
        assert len(pipeline.calls) == 1
        call = pipeline.calls[0]
        assert call["filename"] == f"{connector_id}:users:42.txt"
        assert call["title"] == "users:42"
        assert call["mime_type"] == "text/plain"
        assert call["project_id"] == project_id
        assert call["connector_config_id"] == connector_id

    @pytest.mark.asyncio
    async def test_composite_primary_key_is_dash_joined(self):
        pipeline = _FakePipeline()
        stream = _FakeStream("orders", primary_key=["order_id", "line_id"])
        connector_id = uuid.uuid4()
        connector = _FakeConnector(connector_id, uuid.uuid4())
        record = StreamRecord(data={"order_id": "A1", "line_id": "42"})

        await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        call = pipeline.calls[0]
        assert call["filename"].endswith(":orders:A1-42.txt")


class TestPayloadEncoding:
    @pytest.mark.asyncio
    async def test_payload_is_sorted_json(self):
        pipeline = _FakePipeline()
        stream = _FakeStream("users", primary_key="id")
        connector = _FakeConnector(uuid.uuid4(), uuid.uuid4())
        # Out-of-order keys; serializer must sort them for stable bytes.
        record = StreamRecord(
            data={"zebra": 1, "alpha": 2, "id": "x"},
        )

        await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        payload = pipeline.calls[0]["data"].decode("utf-8")
        # Sorted: alpha, id, zebra
        assert payload.index("alpha") < payload.index("id") < payload.index("zebra")

    @pytest.mark.asyncio
    async def test_datetime_values_are_stringified_via_default(self):
        from datetime import datetime, timezone

        pipeline = _FakePipeline()
        stream = _FakeStream("users", primary_key="id")
        connector = _FakeConnector(uuid.uuid4(), uuid.uuid4())
        record = StreamRecord(
            data={
                "id": "x",
                "created_at": datetime(2026, 4, 1, 12, 0, 0, tzinfo=timezone.utc),
            },
        )

        result = await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        # json.dumps default=str handles datetime without raising
        assert result.status == "processed"
        assert "2026-04-01" in pipeline.calls[0]["data"].decode("utf-8")

    @pytest.mark.asyncio
    async def test_explicit_document_text_and_title_are_used(self):
        pipeline = _FakePipeline()
        stream = _FakeStream("works", primary_key="id")
        connector = _FakeConnector(uuid.uuid4(), uuid.uuid4())
        record = StreamRecord(
            data={
                "id": "W1",
                "title": "JSON title",
                "_lodge_document_title": "Readable paper title",
                "_lodge_document_text": "Readable abstract text.",
            },
        )

        await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        call = pipeline.calls[0]
        assert call["title"] == "Readable paper title"
        assert call["data"].decode("utf-8") == "Readable abstract text."


class TestErrorPaths:
    @pytest.mark.asyncio
    async def test_missing_primary_key_returns_failed(self):
        pipeline = _FakePipeline()
        stream = _FakeStream("users", primary_key="id")
        connector = _FakeConnector(uuid.uuid4(), uuid.uuid4())
        record = StreamRecord(data={"name": "no id here"})

        result = await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        assert result.status == "failed"
        assert "primary key" in (result.error or "").lower()
        # Pipeline must NOT be called when the record is rejected
        assert len(pipeline.calls) == 0

    @pytest.mark.asyncio
    async def test_pipeline_crash_is_caught_and_reported(self):
        pipeline = _FakePipeline(raises=RuntimeError("db connection lost"))
        stream = _FakeStream("users", primary_key="id")
        connector = _FakeConnector(uuid.uuid4(), uuid.uuid4())
        record = StreamRecord(data={"id": "1"})

        result = await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        assert result.status == "failed"
        assert "db connection lost" in (result.error or "")

    @pytest.mark.asyncio
    async def test_pipeline_returns_failed_is_forwarded(self):
        pipeline = _FakePipeline(
            result=_FakePipelineResult(status="failed", error="extraction rejected")
        )
        stream = _FakeStream("users", primary_key="id")
        connector = _FakeConnector(uuid.uuid4(), uuid.uuid4())
        record = StreamRecord(data={"id": "1"})

        result = await ingest_record(
            record=record,
            stream=stream,
            connector=connector,  # type: ignore[arg-type]
            pipeline=pipeline,
            session_factory=_session_factory,
        )

        assert isinstance(result, RecordIngestResult)
        assert result.status == "failed"
        assert result.error == "extraction rejected"
