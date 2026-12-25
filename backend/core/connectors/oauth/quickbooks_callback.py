"""Validate and preserve Intuit's company binding during OAuth callback."""

from __future__ import annotations

import time
from typing import Any

from fastapi import HTTPException, Request

from backend.core.connectors.providers.quickbooks.client import QuickBooksError, company_identity


def callback_realm(request: Request) -> str:
    value = request.query_params.get("realmId")
    try:
        realm, _ = company_identity({"realm_id": value})
    except QuickBooksError as exc:
        raise HTTPException(
            status_code=400, detail="QuickBooks company ID is missing or invalid"
        ) from exc
    return realm


def callback_credentials(realm: str, response: dict[str, Any]) -> dict[str, str]:
    access_token = response.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise HTTPException(status_code=400, detail="QuickBooks did not return an access token")
    return {
        "realm_id": realm,
        "environment": "production",
        "access_token": access_token,
        "expires_at": str(time.time() + float(response.get("expires_in") or 0)),
    }
