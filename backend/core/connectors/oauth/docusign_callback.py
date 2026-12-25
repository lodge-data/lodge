"""Bind a DocuSign sign-in to the user's default signing account.

DocuSign issues tokens for a user, not an account, and serves each account
from its own regional base URI. The callback asks DocuSign's user info
endpoint which account is the user's default and stores that binding with
the tokens, so every later request reaches the right account and region.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from backend.core.connectors.oauth.providers import DOCUSIGN_OAUTH, resolve_endpoints
from backend.core.connectors.providers.docusign.client import (
    ACCOUNT_ID_RE,
    BASE_URI_RE,
)


def userinfo_url() -> str:
    _, token_url = resolve_endpoints(DOCUSIGN_OAUTH)
    return f"https://{urlsplit(token_url).hostname}/oauth/userinfo"


def default_account(userinfo: Any) -> dict[str, str]:
    accounts = userinfo.get("accounts") if isinstance(userinfo, dict) else None
    chosen = next(
        (
            account
            for account in (accounts if isinstance(accounts, list) else [])
            if isinstance(account, dict) and account.get("is_default") is True
        ),
        None,
    )
    if chosen is None:
        raise HTTPException(400, "DocuSign did not report a default signing account")
    account_id = str(chosen.get("account_id") or "")
    base_uri = str(chosen.get("base_uri") or "").rstrip("/")
    if not ACCOUNT_ID_RE.fullmatch(account_id) or not BASE_URI_RE.fullmatch(base_uri):
        raise HTTPException(400, "DocuSign returned an invalid signing account")
    return {
        "account_id": account_id,
        "base_uri": base_uri,
        "account_name": str(chosen.get("account_name") or ""),
    }


def callback_account(token_response: dict[str, Any]) -> dict[str, str]:
    token = token_response.get("access_token")
    if not isinstance(token, str) or not token:
        raise HTTPException(400, "DocuSign did not return an access token")
    try:
        with httpx.Client(timeout=30.0, follow_redirects=False) as client:
            response = client.get(userinfo_url(), headers={"Authorization": f"Bearer {token}"})
    except httpx.RequestError as exc:
        raise HTTPException(502, "DocuSign could not be reached. Try again.") from exc
    if response.status_code != 200:
        raise HTTPException(502, "DocuSign did not describe the signed-in account. Try again.")
    try:
        userinfo = response.json()
    except ValueError as exc:
        raise HTTPException(502, "DocuSign returned an unreadable account description.") from exc
    return default_account(userinfo)
