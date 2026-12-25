"""The Drive setup picker offers folders shared with the signed-in account."""

from __future__ import annotations

import pytest

from backend.core.connectors.oauth import resources
from backend.core.connectors.oauth.resources import GOOGLE_DRIVE_SHARED_WITH_ME, list_resources

pytestmark = pytest.mark.unit


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    seen: list[tuple[str, dict]] = []

    def fake_get(url: str, _token: str, params: dict | None = None) -> dict:
        seen.append((url, dict(params or {})))
        if url.endswith("/drives"):
            return {"drives": [{"id": "drive-1", "name": "Team drive"}]}
        return {"files": [{"id": "folder-1", "name": "Athletics"}]}

    monkeypatch.setattr(resources, "_get", fake_get)
    return seen


def _list(kind: str, parent: str = "root", group: str = "", cursor: str | None = None) -> dict:
    return list_resources(
        "google_drive",
        {"access_token": "token"},
        kind=kind,
        parent=parent,
        group=group,
        cursor=cursor,
    )


def test_shared_with_me_is_offered_first_among_drives(calls) -> None:
    page = _list("groups")
    assert page["items"][0] == {"id": GOOGLE_DRIVE_SHARED_WITH_ME, "name": "Shared with me"}
    assert page["items"][1]["id"] == "drive-1"


def test_later_drive_pages_do_not_repeat_shared_with_me(calls) -> None:
    page = _list("groups", cursor="next")
    assert [item["id"] for item in page["items"]] == ["drive-1"]


def test_shared_with_me_lists_folders_shared_with_the_account(calls) -> None:
    _list("resources", parent=GOOGLE_DRIVE_SHARED_WITH_ME, group=GOOGLE_DRIVE_SHARED_WITH_ME)
    _url, params = calls[-1]
    assert "sharedWithMe" in params["q"]
    assert "in parents" not in params["q"]
    assert "driveId" not in params


def test_folders_inside_a_shared_folder_list_by_parent_without_a_drive(calls) -> None:
    _list("resources", parent="folder-1", group=GOOGLE_DRIVE_SHARED_WITH_ME)
    _url, params = calls[-1]
    assert "'folder-1' in parents" in params["q"]
    assert "driveId" not in params


def test_shared_drives_still_list_within_their_drive(calls) -> None:
    _list("resources", parent="drive-1", group="drive-1")
    _url, params = calls[-1]
    assert params["driveId"] == "drive-1"
    assert params["corpora"] == "drive"
