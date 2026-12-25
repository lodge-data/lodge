"""A Drive connection that turns on only named files reads those files, not the whole Drive."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.core.connectors.providers.google_drive import GoogleDriveStorageProvider
from backend.core.connectors.sources.google_drive import (
    GoogleDriveSource,
    _override_only_file_ids,
    reads_only_file_ids,
)

ALL_OFF = {
    "documents": "off",
    "spreadsheets": "off",
    "images": "off",
    "audio": "off",
    "video": "off",
    "other": "off",
}


def _config(**overrides: Any) -> dict[str, Any]:
    return {
        "ingest": dict(ALL_OFF),
        "ingest_overrides": {
            "sources": {
                "sheetB": {"spreadsheets": "tables"},
                "sheetA": {"spreadsheets": "tables"},
                "turnedOff": {"spreadsheets": "off"},
            }
        },
        **overrides,
    }


def test_only_the_files_turned_on_are_selected() -> None:
    assert _override_only_file_ids(_config()) == ["sheetA", "sheetB"]


def test_a_kind_left_on_keeps_the_whole_listing() -> None:
    config = _config(ingest={**ALL_OFF, "documents": "extract"})
    assert _override_only_file_ids(config) == []


def test_default_ingest_settings_keep_the_whole_listing() -> None:
    config = _config()
    del config["ingest"]
    assert _override_only_file_ids(config) == []


def test_a_folder_override_keeps_the_whole_listing() -> None:
    config = _config()
    config["ingest_overrides"]["folders"] = {"Shared/Sheets": {"spreadsheets": "tables"}}
    assert _override_only_file_ids(config) == []


def test_a_source_key_that_is_not_a_drive_id_keeps_the_whole_listing() -> None:
    config = _config()
    config["ingest_overrides"]["sources"]["Shared/Roster.xlsx"] = {"spreadsheets": "tables"}
    assert _override_only_file_ids(config) == []


def test_unreadable_override_settings_keep_the_whole_listing() -> None:
    assert _override_only_file_ids(_config(ingest_overrides={"bogus": {}})) == []


def test_no_files_turned_on_keeps_the_whole_listing() -> None:
    assert _override_only_file_ids({"ingest": dict(ALL_OFF)}) == []


def test_source_reads_only_the_override_files() -> None:
    provider = GoogleDriveSource({}, _config()).provider
    assert provider.has_selection
    assert provider._file_ids == ["sheetA", "sheetB"]


def test_a_chosen_scope_is_not_replaced_by_overrides() -> None:
    provider = GoogleDriveSource({}, _config(file_ids=["picked"])).provider
    assert provider._file_ids == ["picked"]


def test_pages_are_told_the_files_the_sync_reads() -> None:
    config = _config()
    assert reads_only_file_ids(config) == GoogleDriveSource({}, config).provider._file_ids


def test_pages_are_told_nothing_when_the_connection_names_its_scope() -> None:
    assert reads_only_file_ids(_config(file_ids=["picked"])) == []
    assert reads_only_file_ids(_config(folder_id="F1")) == []
    assert reads_only_file_ids(_config(ingest={**ALL_OFF, "documents": "extract"})) == []


class _Resp:
    def __init__(self, status: int) -> None:
        self.status = status
        self.reason = "scripted"
        self.headers: dict[str, str] = {}


_QUOTA = b'{"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}'


def _provider_with(files: dict[str, Any], *, body: bytes = b"{}") -> Any:
    from googleapiclient.errors import HttpError

    from backend.core.connectors.sources.skipped_items import SkippedItems

    provider = GoogleDriveStorageProvider({}, file_ids=list(files), skipped_items=SkippedItems())
    provider._login = "owner@example.com"

    def read(file_id: str) -> Any:
        value = files[file_id]
        if isinstance(value, int):
            raise HttpError(_Resp(value), body, uri="https://drive.example/api")
        return value

    provider._read_selected_file_sync = read  # type: ignore[method-assign]
    return provider


def _listed(provider: Any) -> list[Any]:
    async def collect() -> list[Any]:
        return [item async for item in provider.iter_files()]

    return asyncio.run(collect())


def test_an_override_file_google_no_longer_finds_is_recorded_while_the_rest_sync() -> None:
    from datetime import datetime, timezone

    from backend.core.storage.base import FileInfo

    present = FileInfo(
        path="kept",
        name="Roster.xlsx",
        size=1,
        modified_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    provider = _provider_with({"gone": 404, "kept": present})
    assert [item.path for item in _listed(provider)] == ["kept"]
    assert [item.item for item in provider._skipped_items] == ["gone"]


def test_the_only_override_file_google_no_longer_finds_fails_the_sync() -> None:
    from backend.core.connectors.providers.google_drive import DriveSelectionUnreadable

    provider = _provider_with({"gone": 404})
    with pytest.raises(DriveSelectionUnreadable, match="can no longer be opened by owner@"):
        _listed(provider)


def test_a_quota_refusal_is_never_skipped() -> None:
    from googleapiclient.errors import HttpError

    provider = _provider_with({"limited": 403}, body=_QUOTA)
    with pytest.raises(HttpError):
        _listed(provider)
    assert len(provider._skipped_items) == 0
