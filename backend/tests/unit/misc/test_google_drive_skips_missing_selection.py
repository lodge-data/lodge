"""A Drive folder or file that is gone or unshared is skipped, not fatal."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from googleapiclient.errors import HttpError

from backend.core.connectors.providers.google_drive import (
    DriveSelectionUnreadable,
    GoogleDriveStorageProvider,
)
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.google_drive import GoogleDriveSource
from backend.tests.unit.misc.google_drive_source_adapter_test_helpers import fake_file

pytestmark = pytest.mark.unit


class _Resp:
    def __init__(self, status: int) -> None:
        self.status = status
        self.reason = "scripted"
        self.headers: dict[str, str] = {}


def _http_error(status: int, reason: str = "notFound") -> HttpError:
    body = f'{{"error": {{"errors": [{{"reason": "{reason}"}}]}}}}'.encode()
    return HttpError(_Resp(status), body, uri="https://drive.example/api")


def _source(folders: list[str], files: list[str]) -> GoogleDriveSource:
    source = GoogleDriveSource({}, {"folder_ids": folders, "file_ids": files})
    source.provider._login = "owner@example.com"
    return source


def _script(source: GoogleDriveSource, *, folders: dict[str, Any], files: dict[str, Any]) -> None:
    """Make each folder and file answer with a result or raise the scripted error."""
    provider: GoogleDriveStorageProvider = source.provider

    def probe(folder_id: str) -> None:
        if isinstance(folders[folder_id], BaseException):
            raise folders[folder_id]

    async def walk(folder_id: str, *_args: Any, **_kwargs: Any):
        yield fake_file(f"in-{folder_id}", f"{folder_id}.txt")

    def read(file_id: str) -> Any:
        if isinstance(files[file_id], BaseException):
            raise files[file_id]
        return fake_file(file_id, f"{file_id}.txt")

    provider._read_folder_sync = probe  # type: ignore[method-assign]
    provider._iter_folder_tree = walk  # type: ignore[method-assign]
    provider._read_selected_file_sync = read  # type: ignore[method-assign]


def _paths(source: GoogleDriveSource) -> list[str]:
    async def collect() -> list[str]:
        return [item.path async for item in source.provider.iter_files()]

    return asyncio.run(collect())


def test_a_missing_folder_is_skipped_and_the_rest_still_sync() -> None:
    source = _source(["gone", "kept"], ["file1"])
    _script(source, folders={"gone": _http_error(404), "kept": None}, files={"file1": None})

    assert _paths(source) == ["in-kept", "file1"]
    skipped = list(source.skipped_items)
    assert [(item.kind, item.item) for item in skipped] == [("Google Drive folder", "gone")]
    assert skipped[0].reason == (
        "It was deleted, moved, or is no longer shared with owner@example.com. "
        "Share it with that login again or pick its replacement."
    )


def test_an_unshared_folder_is_skipped() -> None:
    source = _source(["locked", "kept"], [])
    _script(source, folders={"locked": _http_error(403, "forbidden"), "kept": None}, files={})

    assert _paths(source) == ["in-kept"]
    assert "locked" in source.skipped_items


def test_a_missing_selected_file_is_skipped_and_recorded() -> None:
    source = _source(["kept"], ["gone", "file2"])
    _script(source, folders={"kept": None}, files={"gone": _http_error(404), "file2": None})

    assert _paths(source) == ["in-kept", "file2"]
    assert [(item.kind, item.item) for item in source.skipped_items] == [
        ("Google Drive file", "gone")
    ]


def test_every_selected_item_missing_still_fails_with_the_same_error_kind() -> None:
    source = _source(["f1"], ["file1"])
    _script(source, folders={"f1": _http_error(404)}, files={"file1": _http_error(404)})

    with pytest.raises(DriveSelectionUnreadable) as raised:
        _paths(source)

    assert str(raised.value) == (
        "None of the chosen items can be opened by owner@example.com anymore: 'f1', 'file1'. "
        "Share them with that login again or pick their replacements."
    )
    error = GoogleDriveSource.categorize_error(raised.value)
    assert error.kind == ConnectorErrorKind.FOLDER_NOT_FOUND.value


def test_every_item_unshared_fails_as_permission_drift() -> None:
    source = _source(["f1"], [])
    _script(source, folders={"f1": _http_error(403, "forbidden")}, files={})

    with pytest.raises(DriveSelectionUnreadable) as raised:
        _paths(source)

    error = GoogleDriveSource.categorize_error(raised.value)
    assert error.kind == ConnectorErrorKind.PERMISSION_DRIFT.value


@pytest.mark.parametrize(
    ("status", "reason"),
    [(401, "authError"), (403, "userRateLimitExceeded"), (429, "rateLimitExceeded"), (503, "x")],
)
def test_sign_in_loss_rate_limits_and_outages_on_a_folder_still_raise(
    status: int, reason: str
) -> None:
    source = _source(["f1", "f2"], [])
    _script(source, folders={"f1": _http_error(status, reason), "f2": None}, files={})

    with pytest.raises(HttpError):
        _paths(source)
    assert len(source.skipped_items) == 0


@pytest.mark.parametrize("status", [401, 429, 500])
def test_sign_in_loss_rate_limits_and_outages_on_a_file_still_raise(status: int) -> None:
    source = _source([], ["file1", "file2"])
    _script(source, folders={}, files={"file1": _http_error(status, "x"), "file2": None})

    with pytest.raises(HttpError):
        _paths(source)
    assert len(source.skipped_items) == 0


def test_a_rate_limited_file_403_is_not_skipped() -> None:
    source = _source([], ["file1"])
    _script(source, folders={}, files={"file1": _http_error(403, "rateLimitExceeded")})

    with pytest.raises(HttpError):
        _paths(source)


def test_a_provider_without_skip_recording_raises_on_a_missing_folder() -> None:
    provider = GoogleDriveStorageProvider({}, folder_ids=["gone"])

    def refuse(folder_id: str) -> None:
        raise _http_error(404)

    provider._read_folder_sync = refuse  # type: ignore[method-assign]

    async def listed() -> list[Any]:
        return [item async for item in provider.iter_files()]

    async def walk(*_args: Any, **_kwargs: Any):
        raise _http_error(404)
        yield

    provider._iter_folder_tree = walk  # type: ignore[method-assign]
    with pytest.raises(HttpError):
        asyncio.run(listed())


def test_a_skipped_folder_never_reaches_the_walk_so_nothing_is_removed() -> None:
    # Drive sync only adds and updates documents it lists. It has no step that
    # retires documents a sync did not see, so a skipped folder leaves its
    # documents in place. The walk is never started for it.
    source = _source(["gone"], ["file1"])
    walked: list[str] = []
    _script(source, folders={"gone": _http_error(404)}, files={"file1": None})

    async def walk(folder_id: str, *_args: Any, **_kwargs: Any):
        walked.append(folder_id)
        yield fake_file(folder_id)

    source.provider._iter_folder_tree = walk  # type: ignore[method-assign]

    assert _paths(source) == ["file1"]
    assert walked == []
