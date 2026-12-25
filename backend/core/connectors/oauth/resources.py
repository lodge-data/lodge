"""Named, paginated provider resources for the connection owner's setup picker."""

from urllib.parse import parse_qs, quote, urlsplit

import httpx
from fastapi import HTTPException

#: The Drive picker's "Shared with me" location. Drive ids never contain "!",
#: so this cannot name a real drive or folder. It is never saved: a folder
#: picked there is stored by its own id, which syncs like any other folder.
GOOGLE_DRIVE_SHARED_WITH_ME = "!shared-with-me"


def _get(url: str, token: str, params: dict | None = None) -> dict:
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        response = client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        return response.json()


def list_resources(
    provider: str,
    credentials: dict,
    *,
    kind: str,
    parent: str,
    group: str,
    cursor: str | None,
    search: str = "",
) -> dict:
    """Never follow a browser-supplied URL with provider credentials."""
    token = credentials.get("access_token", "")
    params: dict = {}
    if provider == "google_drive":
        from backend.core.connectors.security.resource_ids import FOLDER_ID_RE

        if not FOLDER_ID_RE.fullmatch(parent) or (group and not FOLDER_ID_RE.fullmatch(group)):
            raise HTTPException(400, "Invalid folder selection")
        params = {"pageSize": 100}
        if cursor:
            params["pageToken"] = cursor
        if kind == "groups":
            url = "https://www.googleapis.com/drive/v3/drives"
            params["fields"] = "nextPageToken,drives(id,name)"
            data = _get(url, token, params)
            rows = data.get("drives", [])
            if not cursor:
                rows = [{"id": GOOGLE_DRIVE_SHARED_WITH_ME, "name": "Shared with me"}, *rows]
        else:
            url = "https://www.googleapis.com/drive/v3/files"
            if search.strip():
                # Search the whole drive by name, as Drive's own search box does.
                escaped = search.strip().replace("\\", "\\\\").replace("'", "\\'")
                where = f"name contains '{escaped}'"
            else:
                where = (
                    "sharedWithMe"
                    if parent == GOOGLE_DRIVE_SHARED_WITH_ME
                    else f"'{parent}' in parents"
                )
            params.update(
                q=f"{where} and trashed = false",
                fields="nextPageToken,files(id,name,mimeType,modifiedTime)",
                orderBy="folder,name",
                supportsAllDrives="true",
                includeItemsFromAllDrives="true",
            )
            if group and group != GOOGLE_DRIVE_SHARED_WITH_ME:
                params.update(driveId=group, corpora="drive")
            data = _get(url, token, params)
            rows = data.get("files", [])
            return {
                "items": [_drive_item(r) for r in rows],
                "cursor": data.get("nextPageToken"),
            }
        return {
            "items": [{"id": r["id"], "name": r["name"]} for r in rows],
            "cursor": data.get("nextPageToken"),
        }
    if provider == "onedrive":
        base = (
            f"https://graph.microsoft.com/v1.0/drives/{quote(group, safe='')}"
            if group
            else "https://graph.microsoft.com/v1.0/me/drive"
        )
        path = "/root/children" if parent == "root" else f"/items/{quote(parent, safe='')}/children"
        params = {"$select": "id,name,folder", "$top": 100}
        if kind == "groups":
            base, path = "https://graph.microsoft.com/v1.0/me/drives", ""
            params["$select"] = "id,name"
        if cursor:
            params["$skiptoken"] = cursor
        data = _get(base + path, token, params)
        next_url = data.get("@odata.nextLink", "")
        next_cursor = parse_qs(urlsplit(next_url).query).get("$skiptoken", [None])[0]
        if next_url and not next_cursor:
            raise HTTPException(502, "OneDrive returned unsupported pagination. Try again.")
        return {
            "items": [
                {"id": r["id"], "name": r["name"]}
                for r in data.get("value", [])
                if kind == "groups" or "folder" in r
            ],
            "cursor": next_cursor,
        }
    if provider == "gmail":
        data = _get("https://gmail.googleapis.com/gmail/v1/users/me/labels", token)
        return {
            "items": [{"id": r["id"], "name": r["name"]} for r in data.get("labels", [])],
            "cursor": None,
        }
    if provider == "google_calendar":
        params = {"maxResults": 250, "showHidden": "true"}
        if cursor:
            params["pageToken"] = cursor
        data = _get("https://www.googleapis.com/calendar/v3/users/me/calendarList", token, params)
        return {
            "items": [
                {"id": r["id"], "name": r.get("summaryOverride") or r.get("summary") or r["id"]}
                for r in data.get("items", [])
            ],
            "cursor": data.get("nextPageToken"),
        }
    if provider == "airtable":
        data = _get(
            "https://api.airtable.com/v0/meta/bases",
            credentials["api_key"],
            {"offset": cursor} if cursor else {},
        )
        return {
            "items": [{"id": r["id"], "name": r["name"]} for r in data.get("bases", [])],
            "cursor": data.get("offset"),
        }
    if provider == "github":
        try:
            page = int(cursor or "1")
            if page < 1:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(400, "Invalid page") from exc
        if kind == "groups":
            path, key = "/user/installations", "installations"
        else:
            if not group.isdigit():
                raise HTTPException(400, "Choose a GitHub account first")
            path, key = f"/user/installations/{group}/repositories", "repositories"
        data = _get(
            "https://api.github.com" + path,
            credentials["personal_access_token"],
            {"per_page": 100, "page": page},
        )
        rows = data.get(key, [])
        items = [
            {"id": str(r["id"]), "name": r["account"]["login"]}
            if kind == "groups"
            else {"id": r["full_name"], "name": r["full_name"]}
            for r in rows
        ]
        return {
            "items": items,
            "cursor": str(page + 1) if page * 100 < data.get("total_count", 0) else None,
        }
    if provider == "slack":
        return _slack_channels(token, cursor)
    if provider == "asana":
        return _asana(token, kind=kind, group=group, cursor=cursor)
    if provider == "jira":
        return _jira(credentials, token, kind=kind, group=group, cursor=cursor)
    raise HTTPException(400, "This provider selects resources during sign-in")


def _drive_item(row: dict) -> dict:
    folder = row.get("mimeType") == "application/vnd.google-apps.folder"
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": "folder" if folder else "file",
        "mime_type": row.get("mimeType"),
        "modified": row.get("modifiedTime"),
    }


def _slack_channels(token: str, cursor: str | None) -> dict:
    params = {
        "types": "public_channel,private_channel",
        "exclude_archived": "true",
        "limit": 200,
    }
    if cursor:
        params["cursor"] = cursor
    data = _get("https://slack.com/api/conversations.list", token, params)
    if data.get("ok") is not True:
        raise HTTPException(502, f"Slack could not list channels: {data.get('error', 'unknown')}")
    items = []
    for row in data.get("channels", []):
        private = bool(row.get("is_private"))
        member = bool(row.get("is_member"))
        items.append(
            {
                "id": row["id"],
                "name": row["name"],
                "kind": "private_channel" if private else "channel",
                # Slack only lets the Lodge app read channels it has been added to.
                "detail": None if member else "Add the Lodge app to this channel to read it",
                "selectable": member,
            }
        )
    next_cursor = (data.get("response_metadata") or {}).get("next_cursor") or None
    return {"items": items, "cursor": next_cursor}


def _asana(token: str, *, kind: str, group: str, cursor: str | None) -> dict:
    params: dict = {"limit": 100}
    if cursor:
        params["offset"] = cursor
    if kind == "groups":
        data = _get("https://app.asana.com/api/1.0/workspaces", token, params)
    else:
        if not group.isdigit():
            raise HTTPException(400, "Choose an Asana workspace first")
        params.update(workspace=group, archived="false", opt_fields="name,team.name")
        data = _get("https://app.asana.com/api/1.0/projects", token, params)
    items = [
        {
            "id": row["gid"],
            "name": row["name"],
            "kind": "workspace" if kind == "groups" else "project",
            "detail": ((row.get("team") or {}).get("name")) if kind != "groups" else None,
        }
        for row in data.get("data", [])
    ]
    return {"items": items, "cursor": (data.get("next_page") or {}).get("offset")}


def _jira(credentials: dict, token: str, *, kind: str, group: str, cursor: str | None) -> dict:
    from backend.core.connectors.oauth.jira_callback import SITES_CREDENTIAL_KEY

    sites = [site for site in credentials.get(SITES_CREDENTIAL_KEY) or [] if isinstance(site, dict)]
    if kind == "groups":
        return {
            "items": [
                {"id": site["url"], "name": site["name"], "kind": "site", "detail": site["url"]}
                for site in sites
            ],
            "cursor": None,
        }
    site = next((item for item in sites if item.get("url") == group), None)
    if site is None:
        raise HTTPException(400, "Choose a Jira site first")
    try:
        start = int(cursor or "0")
        if start < 0:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(400, "Invalid page") from exc
    data = _get(
        f"https://api.atlassian.com/ex/jira/{quote(site['cloud_id'], safe='')}"
        "/rest/api/3/project/search",
        token,
        {"startAt": start, "maxResults": 50, "orderBy": "name"},
    )
    rows = data.get("values", [])
    return {
        "items": [
            {"id": row["key"], "name": row["name"], "kind": "project", "detail": row["key"]}
            for row in rows
        ],
        "cursor": None if data.get("isLast", True) else str(start + len(rows)),
    }
