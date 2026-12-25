"""Google Drive OAuth service construction."""

from __future__ import annotations

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


def build_drive_service(credentials: dict):
    """Build a Google Drive v3 service from a credentials dict.

    credentials must have: refresh_token. The client is the tenant's own
    when its tenant issued the token, otherwise the deployment's.
    """
    return build("drive", "v3", credentials=_google_credentials(credentials), cache_discovery=False)


def build_sheets_service(credentials: dict):
    """A Google Sheets v4 service on the same login; Drive read access reads sheet metadata."""
    return build(
        "sheets", "v4", credentials=_google_credentials(credentials), cache_discovery=False
    )


def _google_credentials(credentials: dict) -> Credentials:
    from backend.core.connectors.oauth.providers import (
        GOOGLE_DRIVE_OAUTH,
        TENANT_CLIENT_CREDENTIAL_KEY,
        OAuthConfigError,
        resolve_client_credentials,
    )

    tenant_id = credentials.get(TENANT_CLIENT_CREDENTIAL_KEY) or None
    if tenant_id:
        client_id, client_secret = resolve_client_credentials(
            GOOGLE_DRIVE_OAUTH, tenant_id=tenant_id
        )
    elif credentials.get("client_id") or credentials.get("client_secret"):
        explicit_id = credentials.get("client_id")
        explicit_secret = credentials.get("client_secret")
        if (
            not isinstance(explicit_id, str)
            or not explicit_id
            or not isinstance(explicit_secret, str)
            or not explicit_secret
        ):
            raise OAuthConfigError("Google Drive requires both explicit client credentials.")
        client_id, client_secret = explicit_id, explicit_secret
    else:
        client_id, client_secret = resolve_client_credentials(GOOGLE_DRIVE_OAUTH)

    creds = Credentials(
        token=None,
        refresh_token=credentials["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=SCOPES,
    )
    if not creds.valid:
        creds.refresh(Request())
    return creds
