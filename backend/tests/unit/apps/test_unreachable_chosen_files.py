"""A sync whose chosen file the login can no longer open fails and names it.

A Drive connection set up for one sheet turned on by per-file settings used to
finish green every run after Google stopped returning that sheet, with its
tables left weeks stale. These tests drive the real sync path: the stream
reader over the real Drive source with Google's answers scripted, then the
worker's failure handler that records the job.
"""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from googleapiclient.errors import HttpError

import backend.workers.connectors.sync_failure as sync_failure
from backend.core.connectors.providers.google_drive import DriveSelectionUnreadable
from backend.core.connectors.runtime import StreamReader
from backend.core.connectors.sources.google_drive import GoogleDriveSource
from backend.core.connectors.sources.skipped_items import ConfiguredItemsUnreadable
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.tests.unit.pipelines.stream_reader_fakes import (
    _DocSessionCM,
    _FakeConnector,
    _FakeOps,
    _FakeSource,
    _file,
)
from backend.workers.connectors.sync_failure import handle_connector_sync_failure

pytestmark = pytest.mark.unit

SHEET = "1FakeSheetForTests_00000000000000000000000B"
OTHER = "1FakeSheetForTests_00000000000000000000000A"
SAVED_NAME = "2026_01_05_Acme_Staff_Access.xlsx"
LOGIN = "owner@example.com"
ALL_OFF = {
    kind: "off" for kind in ("documents", "spreadsheets", "images", "audio", "video", "other")
}
SHEET_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPECTED = (
    f"'{SAVED_NAME}' can no longer be opened by {LOGIN}. "
    "Share it with that login again or pick its replacement."
)


def _override_only(*file_ids: str) -> dict[str, Any]:
    return {
        "ingest": dict(ALL_OFF),
        "ingest_overrides": {"sources": {fid: {"spreadsheets": "tables"} for fid in file_ids}},
    }


class _Resp:
    def __init__(self, status: int) -> None:
        self.status = status
        self.reason = "scripted"
        self.headers: dict[str, str] = {}


class _Call:
    def __init__(self, answer: Any) -> None:
        self._answer = answer

    def execute(self) -> Any:
        if isinstance(self._answer, BaseException):
            raise self._answer
        return self._answer


class _GoogleDrive:
    """Google's answers: each file id maps to its metadata or a refusal status."""

    def __init__(self, files: dict[str, Any]) -> None:
        self._files = files
        self.about_calls = 0

    def files(self) -> "_GoogleDrive":
        return self

    def get(self, *, fileId: str, **_kwargs: Any) -> _Call:
        answer = self._files[fileId]
        if isinstance(answer, int):
            return _Call(HttpError(_Resp(answer), b"{}", uri="https://drive.example/api"))
        return _Call(answer)

    def about(self) -> Any:
        drive = self

        class _About:
            def get(self, **_kwargs: Any) -> _Call:
                drive.about_calls += 1
                return _Call({"user": {"emailAddress": LOGIN}})

        return _About()


def _sheet(file_id: str, name: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": file_id,
        "name": name,
        "mimeType": SHEET_MIME,
        "size": "10",
        "modifiedTime": "2026-11-02T00:00:00Z",
        **extra,
    }


def _drive_reader(
    files: dict[str, Any], *, summary: dict[str, Any] | None = None
) -> tuple[StreamReader, GoogleDriveSource, _GoogleDrive, _DocSessionCM]:
    config = _override_only(*files)
    connector = _FakeConnector(project_id=uuid.uuid4(), config_json=config)
    connector.connector_type = "google_drive"
    connector.last_sync_summary = summary or {"chosen_names": {SHEET: SAVED_NAME}}
    source = GoogleDriveSource({}, config)
    google = _GoogleDrive(files)
    source.provider._service = google
    session = _DocSessionCM([])
    source.bind_runtime(session_factory=lambda: session, connector=connector)
    reader = StreamReader(
        source=source,
        connector=cast(ConnectorConfig, connector),
        pipeline=None,
        session_factory=lambda: session,
        loop=None,
    )
    return reader, source, google, session


async def _sync(reader: StreamReader, source: Any) -> Any:
    return await reader.read_stream(source.streams()[0], lambda _total: _FakeOps())


def _record_failure(exc: Exception, source: Any, monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    monkeypatch.setattr(sync_failure, "writable_connector", lambda _session, _cid: None)
    job_updates: list[dict] = []

    class _Session:
        def __enter__(self) -> "_Session":
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

    handle_connector_sync_failure(
        exc=exc,
        job_id=uuid.uuid4(),
        connector_id=uuid.uuid4(),
        source=source,
        connector_type=source.connector_type,
        sync_started_at=0.0,
        transient_failure_escalation_threshold=5,
        get_session=_Session,
        update_job=lambda _job_id, **kwargs: job_updates.append(kwargs),
        job_result_details=lambda _job_id: {},
        job_progress_counts=lambda _job_id: {},
        update_pipeline_connector_progress=lambda **_kwargs: None,
        release_dispatch_lock_now=lambda: None,
        advance_pipeline_for_connector_job=lambda **_kwargs: None,
        enqueue_retry=lambda *_args: None,
        connector_job_retry_delay_seconds=lambda **_kwargs: 30.0,
    )
    return job_updates


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 403])
async def test_a_chosen_sheet_google_refuses_fails_the_sync_naming_it_and_the_login(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("backend.core.ingestion.handlers.HANDLERS", {})
    reader, source, _google, _session = _drive_reader({SHEET: status})

    with pytest.raises(DriveSelectionUnreadable) as raised:
        await _sync(reader, source)

    assert str(raised.value) == EXPECTED
    job = _record_failure(raised.value, source, monkeypatch)[-1]
    assert job["status"] == "failed"
    kind = "permission_drift" if status == 403 else "folder_not_found"
    assert job["error_message"] == f"Connector sync failed: {kind} -- {EXPECTED}"
    assert job["result_details"]["error_terminal"] is True


@pytest.mark.asyncio
async def test_a_chosen_sheet_in_the_trash_fails_the_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.core.ingestion.handlers.HANDLERS", {})
    trashed = _sheet(SHEET, "Staff Access (old)", trashed=True)
    reader, source, _google, _session = _drive_reader({SHEET: trashed})

    with pytest.raises(DriveSelectionUnreadable) as raised:
        await _sync(reader, source)

    assert str(raised.value).startswith(f"'Staff Access (old)' can no longer be opened by {LOGIN}.")


@pytest.mark.asyncio
async def test_an_unchanged_chosen_sheet_still_succeeds_without_asking_who_is_signed_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.core.ingestion.handlers.HANDLERS", {})
    monkeypatch.setattr(
        "backend.core.connectors.runtime.stream_reader.compute_file_state",
        lambda _file_info, _index: "unchanged",
    )
    reader, source, google, _session = _drive_reader({SHEET: _sheet(SHEET, SAVED_NAME)})

    result = await _sync(reader, source)

    assert result.files_found == 1
    assert result.skipped == 1
    assert len(source.skipped_items) == 0
    assert google.about_calls == 0


@pytest.mark.asyncio
async def test_one_lost_sheet_of_two_is_flagged_and_the_other_still_syncs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.core.ingestion.handlers.HANDLERS", {})
    monkeypatch.setattr(
        "backend.core.connectors.runtime.stream_reader.compute_file_state",
        lambda _file_info, _index: "unchanged",
    )
    reader, source, _google, _session = _drive_reader(
        {SHEET: 404, OTHER: _sheet(OTHER, "SITE WORK LOG")}
    )

    result = await _sync(reader, source)

    assert result.files_found == 1
    [skipped] = list(source.skipped_items)
    assert (skipped.item, skipped.label) == (SHEET, SAVED_NAME)
    assert f"no longer shared with {LOGIN}" in skipped.reason


@pytest.mark.asyncio
async def test_a_file_connection_that_no_longer_lists_its_only_chosen_file_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The check every file connection runs after listing, not only Drive."""
    monkeypatch.setattr("backend.core.ingestion.handlers.HANDLERS", {})
    connector = _FakeConnector(
        project_id=uuid.uuid4(), config_json=_override_only("Reports/q3.xlsx")
    )
    connector.last_sync_summary = {"chosen_names": {"Reports/q3.xlsx": "q3.xlsx"}}
    connector.account_id = None
    connector.credentials_saved_by = None
    source = _FakeSource({}, connector.config_json, files=[_file("Reports/other.xlsx", "o.xlsx")])
    kept = Document(
        project_id=connector.project_id,
        connector_config_id=connector.id,
        title="q3.xlsx",
        source_path="Reports/q3.xlsx",
        content_hash="sha",
        processing_status="complete",
    )
    session = _DocSessionCM([kept])
    reader = StreamReader(
        source=source,
        connector=cast(ConnectorConfig, connector),
        pipeline=None,
        session_factory=lambda: session,
        loop=None,
    )

    with pytest.raises(ConfiguredItemsUnreadable) as raised:
        await reader.read_stream(source.streams()[0], lambda _total: _FakeOps())

    assert str(raised.value) == (
        "'q3.xlsx' can no longer be opened by this connection's login. "
        "Share it with that login again or pick its replacement."
    )
    assert kept.archived_at is None
    job = _record_failure(raised.value, source, monkeypatch)[-1]
    assert job["status"] == "failed"
    assert job["error_message"].startswith("Connector sync failed: folder_not_found -- 'q3.xlsx'")


@pytest.mark.asyncio
async def test_a_chosen_id_that_is_a_folder_or_a_form_is_not_synced_as_a_file() -> None:
    folder = {"id": "fold", "name": "Clients", "mimeType": "application/vnd.google-apps.folder"}
    form = {"id": "form", "name": "Intake", "mimeType": "application/vnd.google-apps.form"}
    source = GoogleDriveSource({}, {"file_ids": ["fold", "form", SHEET]})
    source.provider._service = _GoogleDrive(
        {"fold": folder, "form": form, SHEET: _sheet(SHEET, SAVED_NAME)}
    )

    listed = [item.path async for item in source.provider.iter_files()]

    assert listed == [SHEET]
    assert len(source.skipped_items) == 0


@pytest.mark.asyncio
async def test_a_whole_drive_listing_keeps_only_the_asked_for_extensions() -> None:
    class _Listing(_GoogleDrive):
        def list(self, **_kwargs: Any) -> _Call:
            return _Call({"files": [_sheet("a", "plan.pdf"), _sheet("b", "roster.xlsx")]})

    provider = GoogleDriveSource({}, {}).provider
    provider._service = _Listing({})
    provider._folder_ancestry_sync = lambda _folder_id: []  # type: ignore[method-assign]

    listed = await provider.list_files(extensions=[".pdf"])

    assert [item.path for item in listed] == ["a"]
