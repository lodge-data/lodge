"""Validate and preserve Intuit's company binding during OAuth callback."""

from __future__ import annotations

import time
import uuid
from typing import Any, Literal

from fastapi import HTTPException, Request

from backend.core.connectors.providers.quickbooks.client import QuickBooksError, company_identity

QuickBooksEnvironment = Literal["production", "sandbox"]
QUICKBOOKS_ENVIRONMENT_SECRET_KEY = "oauth.quickbooks.environment"


def quickbooks_environment(
    tenant_id: uuid.UUID | None, *, has_tenant_client: bool
) -> QuickBooksEnvironment:
    """Which Intuit API host matches the QuickBooks OAuth app that issued the token."""
    value: str | None = None
    if has_tenant_client and tenant_id is not None:
        from backend.core.db.session import get_session
        from backend.modules.tenants.secrets import get_secret

        with get_session() as session:
            value = get_secret(
                session, tenant_id=tenant_id, key=QUICKBOOKS_ENVIRONMENT_SECRET_KEY
            )
    else:
        from backend.core.connectors.oauth.platform_apps import platform_app_credentials

        platform_client = platform_app_credentials("oauth.quickbooks")
        if platform_client is not None:
            value = platform_client.get("environment")
    return "sandbox" if value == "sandbox" else "production"


def callback_realm(request: Request) -> str:
    value = request.query_params.get("realmId")
    try:
        realm, _ = company_identity({"realm_id": value})
    except QuickBooksError as exc:
        raise HTTPException(
            status_code=400, detail="QuickBooks company ID is missing or invalid"
        ) from exc
    return realm


def callback_credentials(
    realm: str,
    response: dict[str, Any],
    *,
    environment: QuickBooksEnvironment = "production",
) -> dict[str, str]:
    access_token = response.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise HTTPException(status_code=400, detail="QuickBooks did not return an access token")
    if environment not in ("production", "sandbox"):
        raise HTTPException(
            status_code=400, detail="QuickBooks environment must be production or sandbox"
        )
    return {
        "realm_id": realm,
        "environment": environment,
        "access_token": access_token,
        "expires_at": str(time.time() + float(response.get("expires_in") or 0)),
    }
