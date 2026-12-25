"""Drive selection is rechecked when a source file is read live."""

from types import SimpleNamespace

from backend.core.connectors.providers.google_drive import live_selection


def selection(monkeypatch, config, metadata):
    def call(context, token, method, url, **kwargs):
        return metadata[url.rsplit("/", 1)[-1]]

    monkeypatch.setattr(live_selection, "_call", call)
    return live_selection.file_in_selection(SimpleNamespace(), "token", config, "file")


def test_selected_folder_contains_current_ancestor(monkeypatch):
    metadata = {"file": {"parents": ["nested"]}, "nested": {"parents": ["folder"]}, "folder": {}}
    assert selection(monkeypatch, {"folder_id": "folder"}, metadata)
    assert not selection(monkeypatch, {"folder_id": "other"}, metadata)


def test_selected_file_trashed_and_moved_drive_are_refused(monkeypatch):
    assert not selection(monkeypatch, {"file_ids": ["file"]}, {"file": {"trashed": True}})
    assert not selection(monkeypatch, {"drive_id": "drive"}, {"file": {"driveId": "other"}})
    assert selection(monkeypatch, {"file_ids": ["file"]}, {"file": {}})


def test_cyclic_or_ambiguous_ancestry_is_refused(monkeypatch):
    assert not selection(monkeypatch, {"folder_id": "folder"}, {"file": {"parents": ["file"]}})
    assert not selection(monkeypatch, {"folder_id": "folder"}, {"file": {"parents": ["a", "b"]}})
    assert not selection(monkeypatch, {"file_ids": "file"}, {"file": {}})
    assert not selection(monkeypatch, {"file_ids": ""}, {"file": {}})
    assert not selection(monkeypatch, {"folder_id": 0}, {"file": {}})
    assert not selection(monkeypatch, {"drive_id": False}, {"file": {}})


def test_my_drive_root_does_not_include_shared_drives(monkeypatch):
    shared = {
        "file": {"parents": ["shared"], "driveId": "shared"},
        "shared": {},
        "root": {"id": "my-root"},
    }
    assert not selection(monkeypatch, {"folder_id": "root"}, shared)
    assert selection(monkeypatch, {"folder_id": "root", "drive_id": "shared"}, shared)
    assert not selection(
        monkeypatch, {"folder_id": "root"}, {"file": {}, "root": {"id": "my-root"}}
    )
    assert selection(
        monkeypatch,
        {"folder_id": "root"},
        {"file": {"parents": ["my-root"]}, "my-root": {}, "root": {"id": "my-root"}},
    )
