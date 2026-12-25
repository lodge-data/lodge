"""Find the Jira Cloud sites an Atlassian sign-in can reach.

Atlassian tokens are for a person, not a site. API calls go through
``api.atlassian.com/ex/jira/{cloud id}``, so the callback asks Atlassian which
sites the grant covers and stores each site's address and cloud ID with the
tokens. The setup picker then offers those sites by name.
"""

from __future__ import annotations

import re
from typing import Any

import httpx
from fastapi import HTTPException

ACCESSIBLE_RESOURCES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
CLOUD_ID_RE = re.compile(r"[0-9a-fA-F-]{36}")
SITE_URL_RE = re.compile(r"https://[a-z0-9][a-z0-9-]*\.atlassian\.net")
SITES_CREDENTIAL_KEY = "jira_sites"


def jira_sites(resources: Any) -> list[dict[str, str]]:
    """Each Jira site in an accessible-resources reply, as {cloud_id, url, name}."""
    sites: list[dict[str, str]] = []
    for item in resources if isinstance(resources, list) else []:
        if not isinstance(item, dict):
            continue
        scopes = item.get("scopes")
        # The same cloud ID can name a Confluence container; keep Jira ones.
        if not isinstance(scopes, list) or not any(
            isinstance(scope, str) and scope.endswith(":jira-work") for scope in scopes
        ):
            continue
        cloud_id = str(item.get("id") or "")
        url = str(item.get("url") or "").rstrip("/")
        if CLOUD_ID_RE.fullmatch(cloud_id) and SITE_URL_RE.fullmatch(url):
            sites.append({"cloud_id": cloud_id, "url": url, "name": str(item.get("name") or url)})
    return sites


def callback_sites(token_response: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    token = token_response.get("access_token")
    if not isinstance(token, str) or not token:
        raise HTTPException(400, "Atlassian did not return an access token")
    try:
        with httpx.Client(timeout=30.0, follow_redirects=False) as client:
            response = client.get(
                ACCESSIBLE_RESOURCES_URL,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.RequestError as exc:
        raise HTTPException(502, "Atlassian could not be reached. Try again.") from exc
    if response.status_code != 200:
        raise HTTPException(502, "Atlassian did not list the sites you can reach. Try again.")
    try:
        sites = jira_sites(response.json())
    except ValueError as exc:
        raise HTTPException(502, "Atlassian returned an unreadable site list.") from exc
    if not sites:
        raise HTTPException(
            400, "This Atlassian login can't reach any Jira Cloud site. Sign in with one that can."
        )
    return {SITES_CREDENTIAL_KEY: sites}
