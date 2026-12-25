"""Google Drive admin picker listing helpers."""

from __future__ import annotations


def list_folders_sync(
    service,
    parent: str = "root",
    page_token: str | None = None,
    drive_id: str | None = None,
) -> dict:
    query = (
        "mimeType = 'application/vnd.google-apps.folder' "
        f"and '{parent}' in parents and trashed = false"
    )
    kwargs: dict = {
        "q": query,
        "pageSize": 100,
        "fields": "nextPageToken, files(id, name)",
        "orderBy": "name",
        "supportsAllDrives": True,
        "includeItemsFromAllDrives": True,
    }
    if drive_id:
        kwargs["driveId"] = drive_id
        kwargs["corpora"] = "drive"
    if page_token:
        kwargs["pageToken"] = page_token
    response = service.files().list(**kwargs).execute()
    return {
        "folders": [
            {"id": f["id"], "name": f.get("name", f["id"])} for f in response.get("files", [])
        ],
        "next_page_token": response.get("nextPageToken"),
    }


def list_shared_drives_sync(service, page_token: str | None = None) -> dict:
    kwargs: dict = {
        "pageSize": 100,
        "fields": "nextPageToken, drives(id, name)",
    }
    if page_token:
        kwargs["pageToken"] = page_token
    response = service.drives().list(**kwargs).execute()
    return {
        "drives": [
            {"id": d["id"], "name": d.get("name", d["id"])} for d in response.get("drives", [])
        ],
        "next_page_token": response.get("nextPageToken"),
    }
