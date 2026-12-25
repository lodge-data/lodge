"""A Drive source reads only the folders and files someone chose."""

from __future__ import annotations

import pytest

from backend.core.connectors.oauth import resources
from backend.core.connectors.providers.google_drive import GoogleDriveStorageProvider
from backend.core.connectors.sources.registry import SourceRegistry
from backend.tests.unit.misc.google_drive_source_adapter_test_helpers import FakeDriveService

pytestmark = pytest.mark.unit

FOLDER = "application/vnd.google-apps.folder"


def _file(file_id: str, name: str, parent: str, **extra) -> dict:
    return {
        "id": file_id,
        "name": name,
        "mimeType": "application/pdf",
        "size": "10",
        "modifiedTime": "2026-10-30T10:00:00Z",
        "parents": [parent],
        **extra,
    }


def _service() -> FakeDriveService:
    pages = {
        "trashed = false and 'F1' in parents": {
            "files": [
                _file("a", "plan.pdf", "F1"),
                {"id": "S", "name": "Sub", "mimeType": FOLDER, "parents": ["F1"]},
            ]
        },
        "trashed = false and 'S' in parents": {"files": [_file("b", "notes.pdf", "S")]},
        "trashed = false and 'F2' in parents": {"files": [_file("d", "other.pdf", "F2")]},
    }
    metadata = {
        "F1": {"id": "F1", "name": "Outreach", "parents": []},
        "F2": {"id": "F2", "name": "Other", "parents": []},
        "S": {"id": "S", "name": "Sub", "parents": ["F1"]},
        "a": _file("a", "plan.pdf", "F1"),
        "c": _file("c", "roster.pdf", "root"),
        "gone": _file("gone", "old.pdf", "root", trashed=True),
    }
    return FakeDriveService(pages, metadata)


async def _listed(provider: GoogleDriveStorageProvider) -> list[str]:
    return [item.path async for item in provider.iter_files()]


async def test_chosen_folders_and_files_are_read_once_and_nothing_else() -> None:
    provider = GoogleDriveStorageProvider(
        credentials={}, folder_ids=["F1", "S"], file_ids=["c", "a", "gone"]
    )
    provider._service = _service()
    assert provider.has_selection
    # F1 with its subfolder, S again (already covered), c alone; a only once;
    # the trashed file and the unchosen F2 are never read.
    assert await _listed(provider) == ["a", "b", "c"]
    assert sorted(item.path for item in await provider.list_files()) == ["a", "b", "c"]


async def test_each_chosen_file_read_is_named_for_the_sync_summary() -> None:
    names: dict[str, str] = {}
    provider = GoogleDriveStorageProvider(
        credentials={}, folder_ids=["F1"], file_ids=["c", "a", "gone"], chosen_names=names
    )
    provider._service = _service()
    await _listed(provider)
    # Files inside a chosen folder are not chosen one by one, so only the
    # chosen files are named, including one that is in the trash now.
    assert names == {"c": "roster.pdf", "a": "plan.pdf", "gone": "old.pdf"}


async def test_a_legacy_single_folder_still_syncs_as_before() -> None:
    provider = GoogleDriveStorageProvider(credentials={}, folder_id="F2")
    provider._service = _service()
    assert not provider.has_selection
    assert await _listed(provider) == ["d"]


def test_source_refuses_ids_that_are_not_drive_ids() -> None:
    source = SourceRegistry.get("google_drive")
    with pytest.raises(ValueError, match="folder_ids must be a list"):
        source({}, {"folder_ids": ["../etc"]})
    with pytest.raises(ValueError, match="file_ids must be a list"):
        source({}, {"file_ids": "abc"})


def test_drive_listing_shows_folders_and_files_and_searches_by_name(monkeypatch) -> None:
    calls = []

    def fake_get(url, token, params=None):
        calls.append(params)
        return {
            "files": [
                {"id": "F1", "name": "Outreach", "mimeType": FOLDER},
                {
                    "id": "c",
                    "name": "Roster's list.pdf",
                    "mimeType": "application/pdf",
                    "modifiedTime": "2026-10-30T10:00:00Z",
                },
            ]
        }

    monkeypatch.setattr(resources, "_get", fake_get)
    page = resources.list_resources(
        "google_drive",
        {"access_token": "t"},
        kind="resources",
        parent="root",
        group="",
        cursor=None,
    )
    assert [(item["id"], item["kind"]) for item in page["items"]] == [
        ("F1", "folder"),
        ("c", "file"),
    ]
    assert calls[-1]["q"] == "'root' in parents and trashed = false"
    assert calls[-1]["orderBy"] == "folder,name"
    resources.list_resources(
        "google_drive",
        {"access_token": "t"},
        kind="resources",
        parent="root",
        group="",
        cursor=None,
        search="Roster's",
    )
    assert calls[-1]["q"] == "name contains 'Roster\\'s' and trashed = false"


def _login(connector_type: str, reach: dict):
    from backend.models.connectors.accounts import ConnectorAccount

    return ConnectorAccount(
        connector_type=connector_type,
        display_name="login",
        credentials_encrypted="",
        resource_config=reach,
    )


def test_a_source_may_pick_folders_from_a_login_that_reaches_everything() -> None:
    from backend.core.connectors.security.accounts import enforce_resource_config

    everything = _login("google_drive", {})
    enforce_resource_config(everything, {"folder_ids": ["F1"], "file_ids": ["c"]})
    enforce_resource_config(everything, {"folder_id": "", "drive_id": "", "folder_ids": ["F1"]})


def test_picking_never_escapes_a_login_limited_to_part_of_the_drive() -> None:
    from fastapi import HTTPException

    from backend.core.connectors.security.accounts import enforce_resource_config

    one_shared_drive = _login("google_drive", {"drive_id": "D1"})
    with pytest.raises(HTTPException):
        enforce_resource_config(one_shared_drive, {"drive_id": "D1", "folder_ids": ["elsewhere"]})
    two_folders = _login("google_drive", {"folder_ids": ["F1", "F2"]})
    enforce_resource_config(two_folders, {"folder_ids": ["F2"]})
    with pytest.raises(HTTPException):
        enforce_resource_config(two_folders, {"folder_ids": ["F3"]})
    with pytest.raises(HTTPException):
        enforce_resource_config(two_folders, {"folder_ids": []})


#: A source set up to read two sheets as tables and nothing else.
SHEETS_ONLY = {
    "ingest": {"documents": "off", "spreadsheets": "off", "images": "off"},
    "ingest_overrides": {
        "sources": {"SHEET1": {"spreadsheets": "tables"}, "SHEET2": {"spreadsheets": "tables"}}
    },
}


def test_a_login_that_reaches_everything_serves_any_drive_source() -> None:
    from backend.core.connectors.security.accounts import enforce_resource_config

    # A fresh sign-in limits nothing, empty values included.
    for everything in (
        _login("google_drive", {}),
        _login("google_drive", {"folder_id": "", "drive_id": "", "ingest_overrides": {}}),
    ):
        enforce_resource_config(everything, SHEETS_ONLY)
        enforce_resource_config(everything, {**SHEETS_ONLY, "folder_id": "F1", "drive_id": "D1"})


def test_a_login_whose_owner_picked_sheets_keeps_that_limit() -> None:
    from fastapi import HTTPException

    from backend.core.connectors.security.accounts import enforce_resource_config

    picked = _login("google_drive", SHEETS_ONLY)
    enforce_resource_config(picked, SHEETS_ONLY)
    # Turning file kinds on, or naming another sheet, would read past the pick.
    with pytest.raises(HTTPException):
        enforce_resource_config(picked, {**SHEETS_ONLY, "ingest": {"documents": "extract"}})
    with pytest.raises(HTTPException):
        enforce_resource_config(
            picked,
            {**SHEETS_ONLY, "ingest_overrides": {"sources": {"OTHER": {"spreadsheets": "tables"}}}},
        )
    # Picking folders from it stays allowed, as before.
    enforce_resource_config(picked, {**SHEETS_ONLY, "folder_ids": ["F1"]})


def test_ingest_settings_never_reach_past_a_limited_drive_login() -> None:
    from fastapi import HTTPException

    from backend.core.connectors.security.accounts import enforce_resource_config

    # A per-file override reads that file by id, so it could name a file
    # outside the folder or file the login is limited to.
    for limited in (
        _login("google_drive", {"folder_ids": ["F1"]}),
        _login("google_drive", {"folder_id": "F1"}),
        _login("google_drive", {"file_ids": ["SHEET1"]}),
        _login("google_drive", {"drive_id": "D1"}),
    ):
        with pytest.raises(HTTPException):
            enforce_resource_config(limited, {**SHEETS_ONLY, **limited.resource_config})


def test_only_drive_admits_any_ingest_settings_from_an_unrestricted_login() -> None:
    from fastapi import HTTPException

    from backend.core.connectors.security.accounts import enforce_resource_config

    for other in ("onedrive", "s3", "azure_blob"):
        with pytest.raises(HTTPException):
            enforce_resource_config(_login(other, {}), SHEETS_ONLY)


def test_unrestricted_narrowing_applies_only_where_listed() -> None:
    from fastapi import HTTPException

    from backend.core.connectors.security.accounts import enforce_resource_config

    with pytest.raises(HTTPException):
        enforce_resource_config(_login("s3", {}), {"prefixes": ["private/"]})


def test_false_and_zero_are_real_limits_never_treated_as_absent() -> None:
    from fastapi import HTTPException

    from backend.core.connectors.security.accounts import enforce_resource_config

    with pytest.raises(HTTPException):
        enforce_resource_config(_login("github", {"include_closed": False}), {})
    enforce_resource_config(_login("github", {"folder_id": ""}), {})
