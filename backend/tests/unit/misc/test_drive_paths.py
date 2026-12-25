"""Drive items are described by where they live, never by id."""

import pytest

from backend.core.connectors.oauth import drive_paths as module

FOLDER = "application/vnd.google-apps.folder"
FILES = {
    "root": {"id": "root", "name": "My Drive", "mimeType": FOLDER},
    "clients": {"id": "clients", "name": "Clients", "mimeType": FOLDER, "parents": ["root"]},
    "roster": {
        "id": "roster",
        "name": "SITE WORK LOG",
        "mimeType": "application/vnd.google-apps.spreadsheet",
        "parents": ["clients"],
        "webViewLink": "https://docs.google.com/spreadsheets/d/roster",
    },
    "shared": {"id": "shared", "name": "Budget", "mimeType": "x", "parents": ["hidden"]},
    "ops": {"id": "ops", "name": "Ops", "mimeType": FOLDER, "parents": ["D1"], "driveId": "D1"},
}
DRIVES = {"D1": {"name": "Operations"}}


@pytest.fixture(autouse=True)
def fake_drive(monkeypatch):
    calls: list[str] = []

    def fetch(_client, url, _params):
        calls.append(url)
        key = url.rsplit("/", 1)[-1]
        return (DRIVES if "/drives/" in url else FILES).get(key)

    monkeypatch.setattr(module, "_fetch", fetch)
    return calls


def test_a_file_shows_every_folder_above_it():
    result = module.drive_paths("t", item_ids={"roster"}, drive_ids=set())
    assert result["roster"] == {
        "found": True,
        "name": "SITE WORK LOG",
        "kind": "file",
        "path": ["My Drive", "Clients"],
        "url": "https://docs.google.com/spreadsheets/d/roster",
    }


def test_a_file_shared_on_its_own_sits_under_shared_with_me():
    assert module.drive_paths("t", item_ids={"shared"}, drive_ids=set())["shared"]["path"] == [
        "Shared with me"
    ]


def test_shared_drive_items_start_at_the_drive_name():
    result = module.drive_paths("t", item_ids={"ops"}, drive_ids={"D1"})
    assert result["ops"]["path"] == ["Operations"]
    assert result["D1"]["name"] == "Operations"
    assert result["D1"]["kind"] == "drive"


def test_missing_and_malformed_ids_are_reported_not_fetched(fake_drive):
    result = module.drive_paths("t", item_ids={"gone", "../x"}, drive_ids=set())
    assert result == {"gone": {"found": False}, "../x": {"found": False}}
    assert not any("../x" in url for url in fake_drive)


def test_folders_are_fetched_once(fake_drive):
    module.drive_paths("t", item_ids={"roster", "clients"}, drive_ids=set())
    assert sum(url.endswith("/clients") for url in fake_drive) == 1


def test_drive_ids_in_collects_every_reference():
    items, drives = module.drive_ids_in(
        {
            "folder_ids": ["a"],
            "file_ids": ["b"],
            "folder_id": "c",
            "drive_id": "D",
            "ingest_overrides": {"sources": {"e": {"spreadsheets": "tables"}}, "folders": {}},
        }
    )
    assert items == {"a", "b", "c", "e"}
    assert drives == {"D"}


def test_many_items_are_looked_up_together_and_each_folder_once(fake_drive):
    ids = {"roster", "clients", "shared", "ops"}
    result = module.drive_paths("t", item_ids=ids, drive_ids={"D1"})
    assert set(result) == ids | {"D1"}
    assert result["roster"]["path"] == ["My Drive", "Clients"]
    for key in ("clients", "root", "D1"):
        assert sum(url.endswith(f"/{key}") for url in fake_drive) == 1


def test_a_link_that_is_not_https_is_never_handed_to_the_page(monkeypatch):
    # Pages draw the link as a clickable anchor, so only https ones pass.
    monkeypatch.setitem(FILES, "odd", {**FILES["roster"], "webViewLink": "javascript:alert(1)"})
    assert module.drive_paths("t", item_ids={"odd"}, drive_ids=set())["odd"]["url"] is None
