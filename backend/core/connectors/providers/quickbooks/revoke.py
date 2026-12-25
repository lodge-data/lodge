"""Revoke the Intuit grant before discarding a connected account's tokens."""

from typing import Any

import httpx

from backend.core.connectors.oauth.providers import (
    TENANT_CLIENT_CREDENTIAL_KEY,
    get_provider,
    resolve_client_credentials,
)

REVOKE_URL = "https://developer.api.intuit.com/v2/oauth2/tokens/revoke"


class QuickBooksRevokeError(RuntimeError):
    """The grant could not be revoked; retain credentials so the owner can retry."""


def revoke_grant(credentials: dict[str, Any]) -> None:
    token = credentials.get("refresh_token") or credentials.get("access_token")
    if not isinstance(token, str) or not token:
        raise QuickBooksRevokeError("QuickBooks authorization is missing. Contact support.")
    client_id, client_secret = resolve_client_credentials(
        get_provider("quickbooks"),
        tenant_id=credentials.get(TENANT_CLIENT_CREDENTIAL_KEY),
    )
    try:
        with httpx.Client(timeout=10.0, auth=httpx.BasicAuth(client_id, client_secret)) as client:
            response = client.post(REVOKE_URL, json={"token": token})
            if response.status_code != 200:
                raise QuickBooksRevokeError("QuickBooks could not disconnect. Try again.")
    except httpx.RequestError as exc:
        # Provider errors may contain tokens. Only expose fixed operational messages.
        raise QuickBooksRevokeError("QuickBooks could not be reached. Try again.") from exc
