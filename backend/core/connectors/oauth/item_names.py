"""Names for the items a login was told to reach, looked up by their saved ids.

Selections saved before names were stored keep only ids. Each provider here
answers "what is this id called" for ids that are already saved, so a viewer
sees names without being able to browse the owner's account.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from backend.core.connectors.oauth.flow import OAuthFlowError

#: Lookups per request; a login reaches a few dozen items at most.
MAX_ITEMS = 200
#: Item lookups in flight at once against one provider.
PARALLEL = 8

Found = dict[str, Any]
NOT_FOUND: Found = {"found": False}


class Provider:
    """Fetches JSON from one provider with one connection pool."""

    def __init__(self, client: httpx.Client, credentials: dict, token_key: str) -> None:
        self.client = client
        self.credentials = credentials
        self.token = credentials.get(token_key, "")

    def get(self, url: str, params: dict | None = None) -> dict | None:
        """The body, or None when the login cannot see that item."""
        response = self.client.get(
            url, params=params, headers={"Authorization": f"Bearer {self.token}"}
        )
        if response.status_code in (403, 404):
            return None
        response.raise_for_status()
        return response.json()

    def pages(
        self,
        url: str,
        params: dict,
        rows_key: str,
        next_param: str,
        next_key: Callable[[dict], Any],
    ):
        """Every row of a paged list, at most 20 pages."""
        cursor = None
        for _ in range(20):
            body = self.get(url, {**params, next_param: cursor} if cursor else params) or {}
            yield from body.get(rows_key) or []
            cursor = next_key(body)
            if not cursor:
                return


def https_link(url: Any) -> str | None:
    """Provider links are drawn as clickable links, so only https ones pass."""
    return url if isinstance(url, str) and url.startswith("https://") else None


def look_up_each(
    ids: Iterable[str], lookup: Callable[[str], Found], pattern: re.Pattern | None = None
) -> dict[str, Found]:
    """Look ids up a few at a time; an id that is not well formed is never sent."""
    valid = [item for item in ids if pattern is None or pattern.fullmatch(item)]
    found = {item: NOT_FOUND for item in ids if item not in valid}
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        found.update(zip(valid, pool.map(lookup, valid)))
    return found


def _named(names: dict[str, Found], ids: Iterable[str]) -> dict[str, Found]:
    return {item: names.get(item, NOT_FOUND) for item in ids}


def _asana(api: Provider, ids: list[str], config: dict) -> dict[str, Found]:
    def lookup(gid: str) -> Found:
        body = api.get(
            f"https://app.asana.com/api/1.0/projects/{gid}",
            {"opt_fields": "name,workspace.name,permalink_url"},
        )
        data = (body or {}).get("data") or {}
        if not data.get("name"):
            return NOT_FOUND
        workspace = (data.get("workspace") or {}).get("name")
        return {
            "found": True,
            "name": data["name"],
            "path": [workspace] if workspace else [],
            "url": https_link(data.get("permalink_url")),
        }

    return look_up_each(ids, lookup, re.compile(r"[0-9]+"))


def _slack(api: Provider, ids: list[str], config: dict) -> dict[str, Found]:
    # One paged list instead of a rate-limited call per channel.
    wanted = set(ids)
    names: dict[str, Found] = {}
    params = {"limit": 200, "types": "public_channel,private_channel"}
    for _ in range(20):
        body = api.get("https://slack.com/api/conversations.list", params)
        if not body or body.get("ok") is not True:
            # Slack returns authentication and scope errors with HTTP 200.
            raise OAuthFlowError("Slack could not list channels")
        for channel in body.get("channels") or []:
            if channel.get("id") in wanted and channel.get("name"):
                names[channel["id"]] = {"found": True, "name": f"#{channel['name']}"}
        cursor = (body.get("response_metadata") or {}).get("next_cursor")
        if not cursor or len(names) == len(wanted):
            return _named(names, ids)
        params["cursor"] = cursor
    raise OAuthFlowError("Slack channel lookup did not finish")


def _jira(api: Provider, ids: list[str], config: dict) -> dict[str, Found]:
    from backend.core.connectors.oauth.jira_callback import SITES_CREDENTIAL_KEY

    sites = [s for s in api.credentials.get(SITES_CREDENTIAL_KEY) or [] if isinstance(s, dict)]
    site = next((s for s in sites if s.get("url") == config.get("site_url")), None)
    if site is None or not site.get("cloud_id"):
        return _named({}, ids)
    base = f"https://api.atlassian.com/ex/jira/{quote(site['cloud_id'], safe='')}/rest/api/3"

    def lookup(key: str) -> Found:
        name = (api.get(f"{base}/project/{key}") or {}).get("name")
        return (
            {"found": True, "name": name, "path": [site.get("name") or site["url"]]}
            if name
            else NOT_FOUND
        )

    return look_up_each(ids, lookup, re.compile(r"[A-Z][A-Z0-9_]*"))


def _gmail(api: Provider, ids: list[str], config: dict) -> dict[str, Found]:
    body = api.get("https://gmail.googleapis.com/gmail/v1/users/me/labels") or {}
    return _named(
        {
            label["id"]: {"found": True, "name": label["name"]}
            for label in body.get("labels") or []
            if label.get("id") and label.get("name")
        },
        ids,
    )


def _google_calendar(api: Provider, ids: list[str], config: dict) -> dict[str, Found]:
    names: dict[str, Found] = {}
    for calendar in api.pages(
        "https://www.googleapis.com/calendar/v3/users/me/calendarList",
        {"maxResults": 250, "showHidden": "true"},
        "items",
        "pageToken",
        lambda body: body.get("nextPageToken"),
    ):
        name = calendar.get("summaryOverride") or calendar.get("summary")
        if calendar.get("id") and name:
            names[calendar["id"]] = {"found": True, "name": name}
    return _named(names, ids)


def _airtable(api: Provider, ids: list[str], config: dict) -> dict[str, Found]:
    # Airtable has no single-base lookup, so read the base list the key sees.
    names: dict[str, Found] = {}
    for base in api.pages(
        "https://api.airtable.com/v0/meta/bases",
        {},
        "bases",
        "offset",
        lambda body: body.get("offset"),
    ):
        if base.get("id") and base.get("name"):
            names[base["id"]] = {"found": True, "name": base["name"]}
    return _named(names, ids)


def _onedrive(api: Provider, ids: list[str], config: dict) -> dict[str, Found]:
    drive = config.get("drive_id")
    base = (
        f"https://graph.microsoft.com/v1.0/drives/{quote(str(drive), safe='')}"
        if drive
        else "https://graph.microsoft.com/v1.0/me/drive"
    )

    def lookup(item: str) -> Found:
        body = api.get(f"{base}/items/{quote(item, safe='')}", {"$select": "name,webUrl"}) or {}
        if not body.get("name"):
            return NOT_FOUND
        return {
            "found": True,
            "name": body["name"],
            "kind": "folder",
            "url": https_link(body.get("webUrl")),
        }

    return look_up_each(ids, lookup)


@dataclass(frozen=True)
class _Lookup:
    #: The config key the provider saves chosen items under.
    field: str
    #: The credential holding the bearer token.
    token_key: str
    names: Callable[[Provider, list[str], dict], dict[str, Found]]


_PROVIDERS: dict[str, _Lookup] = {
    "asana": _Lookup("project_ids", "access_token", _asana),
    "slack": _Lookup("channel_ids", "access_token", _slack),
    "jira": _Lookup("project_keys", "access_token", _jira),
    "gmail": _Lookup("label_ids", "access_token", _gmail),
    "google_calendar": _Lookup("calendar_ids", "access_token", _google_calendar),
    "airtable": _Lookup("base_ids", "api_key", _airtable),
    "onedrive": _Lookup("folder_id", "access_token", _onedrive),
}


def can_name(provider: str) -> bool:
    return provider in _PROVIDERS


def item_ids(provider: str, config: dict[str, Any]) -> set[str]:
    """The ids a provider's config names, as strings."""
    lookup = _PROVIDERS.get(provider)
    raw = config.get(lookup.field) if lookup else None
    values = raw if isinstance(raw, list) else [raw]
    return {str(value) for value in values if isinstance(value, (str, int)) and str(value)}


def item_names(
    provider: str, credentials: dict, ids: set[str], config: dict[str, Any]
) -> dict[str, Found]:
    """Each saved id's name, or ``{"found": False}`` when the login cannot see it."""
    lookup = _PROVIDERS.get(provider)
    if lookup is None or not ids:
        return {}
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        api = Provider(client, credentials, lookup.token_key)
        return lookup.names(api, sorted(ids)[:MAX_ITEMS], config)
