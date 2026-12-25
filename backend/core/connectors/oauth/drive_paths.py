"""Names and folder paths for the Drive items a login is already set up to reach.

People recognize a file by where it lives ("My Drive > Clients > Roster"),
never by its id, so every id a login or its sources store is shown this way.
"""

import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

import httpx

from backend.core.connectors.oauth.item_names import https_link, look_up_each
from backend.core.connectors.security.resource_ids import FOLDER_ID_RE

_FILES = "https://www.googleapis.com/drive/v3/files"
_DRIVES = "https://www.googleapis.com/drive/v3/drives"
_FOLDER = "application/vnd.google-apps.folder"
#: Drive folders nest arbitrarily; stop well past any real hierarchy.
_MAX_DEPTH = 32
#: Bounds provider calls for one page view.
MAX_ITEMS = 300


def _fetch(client: httpx.Client, url: str, params: dict[str, str]) -> dict[str, Any] | None:
    response = client.get(url, params=params)
    if response.status_code in (403, 404):
        # Gone, or this login can't see it: the caller says so in words.
        return None
    response.raise_for_status()
    return response.json()


class _Once:
    """Loads each key once, even when several threads ask for it together."""

    def __init__(self, load: Callable[[str], Any]) -> None:
        self._load = load
        self._lock = threading.Lock()
        self._loaded: dict[str, Future] = {}

    def __call__(self, key: str) -> Any:
        with self._lock:
            loaded = self._loaded.get(key)
            first = loaded is None
            if first:
                loaded = self._loaded[key] = Future()
        if first:
            try:
                loaded.set_result(self._load(key))
            except BaseException as exc:
                loaded.set_exception(exc)
                raise
        return loaded.result()


def drive_paths(token: str, *, item_ids: set[str], drive_ids: set[str]) -> dict[str, dict]:
    """Each id maps to {found, name, kind, path, url}; path lists the folders
    above it, starting at "My Drive", a shared drive, or "Shared with me"."""
    with httpx.Client(
        timeout=30, follow_redirects=False, headers={"Authorization": f"Bearer {token}"}
    ) as client:

        @_Once
        def file(file_id: str) -> dict[str, Any] | None:
            if not FOLDER_ID_RE.fullmatch(file_id):
                return None
            return _fetch(
                client,
                f"{_FILES}/{file_id}",
                {
                    "fields": "id,name,mimeType,parents,driveId,webViewLink",
                    "supportsAllDrives": "true",
                },
            )

        @_Once
        def drive_name(drive_id: str) -> str | None:
            if not FOLDER_ID_RE.fullmatch(drive_id):
                return None
            row = _fetch(client, f"{_DRIVES}/{drive_id}", {"fields": "name"})
            return row.get("name") if row else None

        def ancestors(row: dict[str, Any]) -> list[str]:
            path: list[str] = []
            drive_id = row.get("driveId")
            current = (row.get("parents") or [None])[0]
            for _ in range(_MAX_DEPTH):
                if not current:
                    break
                if drive_id and current == drive_id:
                    path.insert(0, drive_name(drive_id) or "Shared drive")
                    return path
                parent = file(current)
                if parent is None:
                    # Its folder isn't visible to this login: it was shared on its own.
                    path.insert(0, "Shared with me")
                    return path
                path.insert(0, parent["name"])
                current = (parent.get("parents") or [None])[0]
            return path

        def describe_item(item_id: str) -> dict:
            row = file(item_id)
            if row is None:
                return {"found": False}
            return {
                "found": True,
                "name": row["name"],
                "kind": "folder" if row.get("mimeType") == _FOLDER else "file",
                "path": ancestors(row),
                "url": https_link(row.get("webViewLink")),
            }

        def describe_drive(drive_id: str) -> dict:
            name = drive_name(drive_id)
            if not name:
                return {"found": False}
            return {
                "found": True,
                "name": name,
                "kind": "drive",
                "path": [],
                "url": f"https://drive.google.com/drive/folders/{drive_id}",
            }

        # Each item walks its folders one call at a time, so items are looked
        # up a few at once; a folder several items share is fetched once.
        return look_up_each(sorted(item_ids)[:MAX_ITEMS], describe_item) | look_up_each(
            sorted(drive_ids)[:MAX_ITEMS], describe_drive
        )


def drive_ids_in(config: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Every Drive item and shared drive a stored config refers to."""
    items: set[str] = set()
    for key in ("folder_ids", "file_ids"):
        items |= {value for value in config.get(key) or [] if isinstance(value, str) and value}
    if isinstance(config.get("folder_id"), str) and config["folder_id"]:
        items.add(config["folder_id"])
    overrides = config.get("ingest_overrides")
    if isinstance(overrides, dict) and isinstance(overrides.get("sources"), dict):
        items |= {key for key in overrides["sources"] if isinstance(key, str) and key}
    drive = config.get("drive_id")
    return items, ({drive} if isinstance(drive, str) and drive else set())
