"""Whether a Drive file is still inside a Google Drive connection's selection.

A file Lodge ingested may since have moved out of the folders, or been
removed from the files, the connection was set up with. Reading it live or
writing to it must stop there: the owner selected what Lodge may touch.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from backend.core.connectors.providers.google_drive.sheets_writeback import _call
from backend.core.connectors.writers import WriteContext


def file_in_selection(
    context: WriteContext, token: str, config: dict[str, Any], file_id: str
) -> bool:
    """Recheck the provider selection: a previously ingested file may have moved."""
    folders_raw = config.get("folder_ids")
    files_raw = config.get("file_ids")
    folders_raw = [] if folders_raw is None else folders_raw
    files_raw = [] if files_raw is None else files_raw
    if not isinstance(folders_raw, list) or not isinstance(files_raw, list):
        return False
    if any(not isinstance(value, str) or not value for value in [*folders_raw, *files_raw]):
        return False
    folders = set(folders_raw)
    files = set(files_raw)
    folder = config.get("folder_id")
    if folder is not None and not isinstance(folder, str):
        return False
    if not folders and not files and folder:
        folders.add(folder)
    drive = config.get("drive_id")
    if drive is not None and not isinstance(drive, str):
        return False
    drive = drive or None
    selected_file = file_id in files
    current = file_id
    seen: set[str] = set()
    for _ in range(100):
        if current in seen:
            return False
        seen.add(current)
        metadata = _call(
            context,
            token,
            "GET",
            f"https://www.googleapis.com/drive/v3/files/{quote(current, safe='')}",
            params={"fields": "id,parents,driveId,trashed", "supportsAllDrives": "true"},
        )
        if metadata.get("trashed"):
            return False
        if current == file_id and drive and metadata.get("driveId") != drive:
            return False
        if selected_file or current in folders or (not folders and not files):
            return True
        parents = metadata.get("parents") or []
        if not isinstance(parents, list) or any(not isinstance(parent, str) for parent in parents):
            return False
        if not parents:
            if "root" not in folders:
                return False
            if drive:
                return current == drive
            root = _call(
                context,
                token,
                "GET",
                "https://www.googleapis.com/drive/v3/files/root",
                params={"fields": "id,trashed", "supportsAllDrives": "true"},
            )
            return not root.get("trashed") and root.get("id") == current
        if len(parents) != 1:
            return False
        current = str(parents[0])
    return False


__all__ = ["file_in_selection"]
