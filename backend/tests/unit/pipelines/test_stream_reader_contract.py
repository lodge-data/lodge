"""Contract tests: every ``StateMode`` honors cancel + progress.

The regression this pins: the connector worker's ``should_cancel`` was wired
through ``StreamReader.read_stream``, but only the ``"external"`` path
checked it. The ``"internal"`` path (used by Gmail, Postgres, and
every future API-style source) silently ignored the flag, so a
cancel request from the operator never reached the worker and the
modal hung on "cancelling…" until the sync completed naturally.

This file locks the contract: for **every** value of
``backend.core.connectors.sources.base.StateMode``, a StreamReader
constructed with ``should_cancel=lambda: True`` MUST raise
``SyncCancelledError`` at the first record/file boundary, and one
with an ``on_file_progress`` callback MUST fire that callback at
least once per record processed.

Adding a new state_mode (e.g. ``"external-batch"``) without wiring
it into ``read_stream`` is also caught structurally by the
``_assert_never`` exhaustiveness guard in
``backend/core/connectors/runtime/stream_reader.py``; this file is
the runtime backstop for the same invariant.
"""

from __future__ import annotations

import typing
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator, ClassVar, Optional

import pytest

from backend.core.connectors.runtime import (
    StreamReader,
    SyncCancelledError,
    SyncResult,
)
from backend.core.connectors.sources.base import (
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.storage.base import FileInfo

pytestmark = pytest.mark.unit


def _all_state_modes() -> list[str]:
    """Pull every literal value from the ``StateMode`` alias.

    typing.get_args on a Literal returns the tuple of accepted strings.
    Keeps the test parametrization auto-discovered so a new literal
    value is automatically tested.
    """
    return [str(a) for a in typing.get_args(StateMode)]


def _make_external_stream() -> Stream:
    """A minimal external-state stream that yields a few files."""

    class _Files(Stream):
        name = "files"
        primary_key = "path"
        cursor_field = None
        state_mode: ClassVar[StateMode] = "external"

        async def read_records(
            self,
            sync_mode: SyncMode,
            stream_state: Optional[dict[str, Any]] = None,
        ) -> AsyncIterator[StreamRecord]:
            del sync_mode, stream_state
            for i in range(5):
                fi = FileInfo(
                    path=f"p{i}",
                    name=f"f{i}.txt",
                    size=10,
                    modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
                    mime_type="text/plain",
                )
                yield StreamRecord(data=fi.model_dump(), file_info=fi)

    return _Files()


def _make_internal_stream() -> Stream:
    """A minimal internal-state stream that yields a few records."""

    class _Records(Stream):
        name = "records"
        primary_key = "id"
        cursor_field = "id"
        state_mode: ClassVar[StateMode] = "internal"

        def get_updated_state(self, current_state, latest_record):
            return {"last_id": latest_record.get("id", 0)}

        async def read_records(
            self,
            sync_mode: SyncMode,
            stream_state: Optional[dict[str, Any]] = None,
        ) -> AsyncIterator[StreamRecord]:
            del sync_mode, stream_state
            for i in range(5):
                yield StreamRecord(data={"id": i}, file_info=None)

    return _Records()


# Map state_mode -> stream factory. The contract test parameterises
# over every StateMode value and looks up its factory here. If a new
# state mode is added without a factory, ``test_every_state_mode_has_a_test_factory``
# fails with a clear message telling the developer to register one.
_STREAM_FACTORIES = {
    "external": _make_external_stream,
    "internal": _make_internal_stream,
}


class _FakeConnector:
    def __init__(self) -> None:
        self.id = uuid.uuid4()
        self.project_id = uuid.uuid4()
        self.config_json: dict[str, Any] = {"ingest": {"documents": "extract"}}
        self.connector_type = "_contract_fake"


class _FakeSource:
    """Stand-in source. Only the few attributes StreamReader reads
    are present; everything else is duck-typed away."""

    connector_type = "_contract_fake"
    provider = object()

    def materialized_source_path(self, _stream) -> Optional[str]:
        return None


class _FakeOps:
    def __init__(self) -> None:
        self.start_index = 0
        self.metrics: Optional[dict] = None

    def __enter__(self) -> "_FakeOps":
        return self

    def __exit__(self, *a) -> None:
        return None

    def log_decision(self, *a, **kw) -> None: ...
    def log_error(self, *a, **kw) -> None: ...
    def checkpoint(self, _idx: int) -> None: ...
    def update_progress(self, **kw) -> None: ...
    def update_metrics(self, metrics: dict) -> None:
        self.metrics = metrics


class _NoopSession:
    """Bare-bones session fake. Methods are no-ops because the test
    monkey-patches the few helpers that actually read from the DB.
    """

    def __enter__(self) -> "_NoopSession":
        return self

    def __exit__(self, *a) -> None:
        return None

    def add(self, _obj) -> None:
        return None

    def commit(self) -> None:
        return None


def _session_factory() -> _NoopSession:
    return _NoopSession()


def _make_reader(
    *,
    state_mode: str,
    should_cancel=None,
    on_file_progress=None,
    on_extraction_progress=None,
) -> tuple[StreamReader, Stream]:
    stream = _STREAM_FACTORIES[state_mode]()
    connector = typing.cast(Any, _FakeConnector())
    reader = StreamReader(
        source=typing.cast(Any, _FakeSource()),
        connector=connector,
        pipeline=object(),
        session_factory=typing.cast(Any, _session_factory),
        loop=None,
        should_cancel=should_cancel,
        on_file_progress=on_file_progress,
        on_extraction_progress=on_extraction_progress,
    )
    return reader, stream


class _OkIngestResult:
    status = "processed"
    document_id = None
    file_id = None
    error = None


class _OkHandler:
    async def handle(self, **kw):
        return _OkIngestResult()


class _ProgressHandler:
    async def handle(self, **kw):
        kw["on_extraction_progress"](
            {
                "phase": "codex_visual_extraction",
                "page_number": 2,
                "page_count": 5,
                "pages_completed": 2,
                "status": "complete",
            }
        )
        return _OkIngestResult()


async def _fake_ingest_record(*a, **kw):
    return _OkIngestResult()


def _stub_external_path_deps(monkeypatch: pytest.MonkeyPatch) -> None:
    """External-state path reads from DB indices + handler registry.
    Stub at the import sites used by StreamReader (the module imports
    the helpers eagerly, so patching the *source* module is too late;
    patch the local references).
    """
    monkeypatch.setattr(
        "backend.core.connectors.runtime.stream_reader.build_existing_doc_index",
        lambda *a, **kw: {},
    )
    monkeypatch.setattr(
        "backend.core.connectors.runtime.stream_reader.compute_file_state",
        lambda *a, **kw: "new",
    )
    monkeypatch.setattr(
        "backend.core.ingestion.handlers.HANDLERS",
        {("documents", "extract"): _OkHandler()},
    )
    # ``_reconcile_connector_documents`` issues a DB read that the
    # NoopSession can't service. The reconcile output isn't on the
    # cancel/progress contract path so we return an empty dict.
    monkeypatch.setattr(
        StreamReader,
        "_reconcile_connector_documents",
        lambda self, _files, _index: {},
    )
    # ``structured_group_summaries`` is a no-op informational pass.
    # It's imported lazily inside read_stream so we patch the source
    # module (the lazy import resolves to that attribute each call).
    monkeypatch.setattr(
        "backend.core.ingestion.structured_tables.structured_group_summaries",
        lambda _files: None,
    )


def _stub_internal_path_deps(monkeypatch: pytest.MonkeyPatch) -> None:
    """Internal-state path persists cursors + dispatches via record_ingester.

    The internal path imports ``ingest_record`` lazily *inside*
    ``_read_internal_state_stream``, so patching the source module is
    fine. The cursor helpers (_load_stream_state / _persist_stream_state)
    are instance methods on StreamReader, so we shadow them with no-ops
    via monkeypatch on the class.
    """
    monkeypatch.setattr(
        "backend.core.connectors.ingesters.record_ingester.ingest_record",
        _fake_ingest_record,
    )
    monkeypatch.setattr(
        StreamReader,
        "_load_stream_state",
        lambda self, _name: {},
    )
    monkeypatch.setattr(
        StreamReader,
        "_persist_stream_state",
        lambda self, _name, _state: None,
    )
    monkeypatch.setattr(
        StreamReader,
        "_should_force_transaction_bootstrap",
        lambda self, _stream, _state, _path: False,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("state_mode", _all_state_modes())
async def test_every_state_mode_honors_should_cancel(
    state_mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cancel contract. Every state_mode must raise SyncCancelledError
    when the flag is set before the first record is processed. This is
    the invariant the Gmail incident violated.
    """
    assert state_mode in _STREAM_FACTORIES, (
        f"No stream factory registered for state_mode {state_mode!r}. "
        "Add one in _STREAM_FACTORIES so the cancel contract is tested."
    )

    _stub_external_path_deps(monkeypatch)
    _stub_internal_path_deps(monkeypatch)

    reader, stream = _make_reader(
        state_mode=state_mode,
        should_cancel=lambda: True,
    )
    fake_ops = _FakeOps()

    with pytest.raises(SyncCancelledError):
        await reader.read_stream(stream, lambda total: fake_ops)


@pytest.mark.asyncio
@pytest.mark.parametrize("state_mode", _all_state_modes())
async def test_every_state_mode_fires_on_file_progress(
    state_mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live-progress contract. Every state_mode must fire
    on_file_progress at least once per record so the SSE stream sees
    counts climb instead of jumping from 0 to N at the final commit.
    """
    assert state_mode in _STREAM_FACTORIES

    _stub_external_path_deps(monkeypatch)
    _stub_internal_path_deps(monkeypatch)

    progress_calls: list[tuple[int, int, int, int]] = []

    def _on_progress(result: SyncResult) -> None:
        progress_calls.append((result.files_found, result.processed, result.skipped, result.failed))

    reader, stream = _make_reader(
        state_mode=state_mode,
        on_file_progress=_on_progress,
    )
    fake_ops = _FakeOps()
    result = await reader.read_stream(stream, lambda total: fake_ops)

    assert len(progress_calls) == 5, (
        f"state_mode={state_mode}: expected 5 on_file_progress calls, got {len(progress_calls)}"
    )
    # Monotonic non-decrease of total work across calls.
    for prev, curr in zip(progress_calls, progress_calls[1:]):
        prev_total = prev[1] + prev[2] + prev[3]
        curr_total = curr[1] + curr[2] + curr[3]
        assert curr_total >= prev_total, (
            f"state_mode={state_mode}: progress went backwards ({prev_total} -> {curr_total})"
        )
    # Final callback's counts match the returned result -- callers
    # can rely on the last call being authoritative.
    last = progress_calls[-1]
    assert last[1] == result.processed
    assert last[2] == result.skipped
    assert last[3] == result.failed


@pytest.mark.asyncio
async def test_external_stream_reports_page_progress_and_terminal_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_external_path_deps(monkeypatch)
    monkeypatch.setattr(
        "backend.core.ingestion.handlers.HANDLERS",
        {("documents", "extract"): _ProgressHandler()},
    )
    progress: list[tuple[str, dict[str, Any]]] = []
    reader, stream = _make_reader(
        state_mode="external",
        on_extraction_progress=lambda filename, event, _result: progress.append(
            (filename, dict(event))
        ),
    )

    result = await reader.read_stream(stream, lambda total: _FakeOps())

    assert result.processed == 5
    assert progress[0] == (
        "f0.txt",
        {
            "phase": "codex_visual_extraction",
            "page_number": 2,
            "page_count": 5,
            "pages_completed": 2,
            "status": "complete",
        },
    )
    assert progress[1][0] == "f0.txt"
    assert progress[1][1]["status"] == "processed"
    assert progress[1][1]["terminal"] is True


@pytest.mark.asyncio
async def test_progress_persistence_failure_does_not_fail_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_external_path_deps(monkeypatch)
    monkeypatch.setattr(
        "backend.core.ingestion.handlers.HANDLERS",
        {("documents", "extract"): _ProgressHandler()},
    )
    reader, stream = _make_reader(
        state_mode="external",
        on_extraction_progress=lambda *_args: (_ for _ in ()).throw(
            RuntimeError("progress database unavailable")
        ),
    )

    result = await reader.read_stream(stream, lambda total: _FakeOps())

    assert result.processed == 5
    assert result.failed == 0


@pytest.mark.asyncio
async def test_internal_stream_persists_cursor_before_transient_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transient API error after processed records should resume from
    the last completed record, not from the prior checkpoint window.
    """

    class _FailingRecords(Stream):
        name = "records"
        primary_key = "id"
        cursor_field = "id"
        state_mode: ClassVar[StateMode] = "internal"

        def get_updated_state(self, current_state, latest_record):
            del current_state
            return {"last_id": latest_record.get("id", 0)}

        async def read_records(
            self,
            sync_mode: SyncMode,
            stream_state: Optional[dict[str, Any]] = None,
        ) -> AsyncIterator[StreamRecord]:
            del sync_mode, stream_state
            yield StreamRecord(data={"id": 1}, file_info=None)
            yield StreamRecord(data={"id": 2}, file_info=None)
            raise TimeoutError("upstream page timed out")

    _stub_internal_path_deps(monkeypatch)
    persisted_states: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        StreamReader,
        "_persist_stream_state",
        lambda self, name, state: persisted_states.append((name, dict(state))),
    )

    connector = typing.cast(Any, _FakeConnector())
    reader = StreamReader(
        source=typing.cast(Any, _FakeSource()),
        connector=connector,
        pipeline=object(),
        session_factory=typing.cast(Any, _session_factory),
        loop=None,
    )

    with pytest.raises(TimeoutError):
        await reader.read_stream(_FailingRecords(), lambda total: _FakeOps())

    assert persisted_states == [("records", {"last_id": 2})]


@pytest.mark.asyncio
async def test_internal_tabular_stream_counts_skipped_status_without_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _SkippedRecords(Stream):
        name = "records"
        primary_key = "id"
        cursor_field = "id"
        state_mode: ClassVar[StateMode] = "internal"
        emit_documents = False

        def get_updated_state(self, current_state, latest_record):
            del current_state
            return {"last_id": latest_record.get("id", 0)}

        async def read_records(
            self,
            sync_mode: SyncMode,
            stream_state: Optional[dict[str, Any]] = None,
        ) -> AsyncIterator[StreamRecord]:
            del sync_mode, stream_state
            yield StreamRecord(
                data={"id": 1, "status": "skipped", "skip_reason": "upstream 403"},
                file_info=None,
            )
            yield StreamRecord(data={"id": 2}, file_info=None)

    _stub_internal_path_deps(monkeypatch)
    reader = StreamReader(
        source=typing.cast(Any, _FakeSource()),
        connector=typing.cast(Any, _FakeConnector()),
        pipeline=object(),
        session_factory=typing.cast(Any, _session_factory),
        loop=None,
    )

    result = await reader.read_stream(_SkippedRecords(), lambda total: _FakeOps())

    assert result.skipped == 1
    assert result.processed == 1
    assert result.failed == 0


def test_every_state_mode_has_a_test_factory() -> None:
    """Drift gate: every StateMode literal must have a stream factory
    registered in this file. Adding a literal without a factory leaves
    that state mode's cancel + progress contract un-tested, which is
    the root cause of the Gmail incident.
    """
    missing = set(_all_state_modes()) - set(_STREAM_FACTORIES.keys())
    assert not missing, (
        f"StateMode value(s) {sorted(missing)!r} have no stream factory "
        "in _STREAM_FACTORIES. Register one so the cancel + progress "
        "contract tests cover this mode."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("reprocess, expected", [(False, (0, 5)), (True, (5, 0))])
async def test_a_reprocess_sync_reingests_files_the_source_reports_unchanged(
    reprocess: bool, expected: tuple[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A renderer fix changes no source timestamps, so without reprocess the
    existing documents would never pick it up."""
    _stub_external_path_deps(monkeypatch)
    monkeypatch.setattr(
        "backend.core.connectors.runtime.stream_reader.compute_file_state",
        lambda *a, **kw: "unchanged",
    )
    stream = _make_external_stream()
    reader = StreamReader(
        source=typing.cast(Any, _FakeSource()),
        connector=typing.cast(Any, _FakeConnector()),
        pipeline=object(),
        session_factory=typing.cast(Any, _session_factory),
        loop=None,
        reprocess=reprocess,
    )

    result = await reader.read_stream(stream, lambda total: _FakeOps())

    assert (result.processed, result.skipped) == expected
