from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, AsyncIterator, ClassVar, Optional

from backend.core.connectors.sources.base import (
    ConfigSpec,
    Source,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.storage.base import FileInfo
from backend.models.documents.documents import Document


def _file(path: str, name: str, mime: str = "text/plain", size: int = 10) -> FileInfo:
    return FileInfo(
        path=path,
        name=name,
        size=size,
        modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        mime_type=mime,
    )


class _FakeFileStream(Stream):
    """Yields a fixed list of FileInfo wrapped in StreamRecords."""

    name = "files"
    primary_key = "path"
    cursor_field = None
    state_mode: ClassVar[StateMode] = "external"

    def __init__(self, files: list[FileInfo]) -> None:
        self._files = files

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        for fi in self._files:
            yield StreamRecord(data=fi.model_dump(), file_info=fi)


class _FakeProvider:
    """Stand-in so Source.provider exposes something handlers could read_file on."""


class _FakeSource(Source):
    connector_type = "_fake_files"

    def __init__(
        self,
        credentials: dict[str, Any],
        config: dict[str, Any],
        files: list[FileInfo],
    ) -> None:
        super().__init__(credentials, config)
        self._files = files
        self._provider = _FakeProvider()

    @property
    def provider(self) -> Any:
        return self._provider

    def check_connection(self) -> tuple[bool, Optional[str]]:
        return True, None

    def streams(self) -> list[Stream]:
        return [_FakeFileStream(self._files)]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Fake files",
            config_schema={"type": "object", "properties": {}},
            credentials_schema={"type": "object", "properties": {}},
        )


@dataclass
class _FakeHandlerResult:
    status: str
    document_id: Optional[uuid.UUID] = None
    file_id: Optional[uuid.UUID] = None
    error: Optional[str] = None


class _FakeHandler:
    """Async handler that returns a scripted result or raises on demand."""

    def __init__(self, result: Any = None, raises: Optional[Exception] = None) -> None:
        self._result = result
        self._raises = raises
        self.calls: list[dict] = []

    async def handle(self, **kwargs) -> Any:
        self.calls.append(kwargs)
        if self._raises is not None:
            raise self._raises
        return self._result


class _FakeOps:
    """Stand-in for PipelineOps with in-memory call recording."""

    def __init__(self, start_index: int = 0) -> None:
        self.start_index = start_index
        self.decisions: list[tuple] = []
        self.errors: list[tuple] = []
        self.checkpoints: list[int] = []
        self.progress_updates: list[dict] = []
        self.metrics: Optional[dict] = None

    def __enter__(self) -> "_FakeOps":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        return None

    def log_decision(self, display_name, status, *, details=None, reasoning=None) -> None:
        self.decisions.append((display_name, status, details, reasoning))

    def log_error(self, display_name, message) -> None:
        self.errors.append((display_name, message))

    def checkpoint(self, idx: int) -> None:
        self.checkpoints.append(idx)

    def update_progress(self, *, processed, skipped, failed) -> None:
        self.progress_updates.append({"processed": processed, "skipped": skipped, "failed": failed})

    def update_metrics(self, metrics: dict) -> None:
        self.metrics = metrics


class _FakeConnector:
    """Minimal stand-in for a detached ConnectorConfig snapshot."""

    def __init__(
        self,
        project_id: uuid.UUID,
        config_json: Optional[dict] = None,
    ) -> None:
        self.id = uuid.uuid4()
        self.project_id = project_id
        self.config_json = config_json or {"ingest": {"documents": "extract"}}
        self.connector_type = "_fake_files"


class _FakeSessionCM:
    """Session context manager that yields a session with a no-op exec."""

    def __enter__(self) -> Any:
        class _S:
            def exec(self, _stmt):
                class _R:
                    def all(self_inner):
                        return []

                return _R()

        return _S()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        return None


def _session_factory() -> _FakeSessionCM:
    return _FakeSessionCM()


class _DocSessionCM:
    def __init__(self, docs: list[Document]) -> None:
        self.docs = docs
        self.commits = 0

    def __enter__(self) -> "_DocSessionCM":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        return None

    def exec(self, _stmt):
        docs = self.docs

        class _R:
            def all(self_inner):
                return docs

        return _R()

    def get(self, _model, doc_id):
        for doc in self.docs:
            if doc.id == doc_id:
                return doc
        return None

    def add(self, _doc) -> None:
        return None

    def commit(self) -> None:
        self.commits += 1
