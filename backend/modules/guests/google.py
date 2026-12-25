"""Signing a published app's guest in with Google.

The guest signs in to Google through Lodge's Google app (the tenant's own
``oauth.google`` client when it stored one, else the deployment's, as for
Google connectors) with the ``openid email`` scopes only. The authorization
request carries ``state``, a ``nonce`` and a PKCE challenge; the code comes back
to Lodge, which exchanges it for an ID token straight from Google's token
endpoint.

Google's address counts only when Google says it verified it, and only for a
guest of the app's tenant who was invited at exactly that address and is not
suspended. Lodge then issues the same single-use link an email would carry,
marked ``identity_provider``, so using it verifies pending record links by that
method. Nothing here creates a guest or reveals whether an address was invited.
"""

from __future__ import annotations

import hmac
import uuid
from dataclasses import replace
from types import MappingProxyType
from typing import Any
from urllib.parse import urlencode

import jwt
from sqlmodel import Session

from backend.core.connectors.oauth.flow import (
    OAuthFlowError,
    build_authorize_url,
    exchange_code_for_credentials,
)
from backend.core.connectors.oauth.google import GOOGLE_DRIVE_OAUTH
from backend.core.connectors.oauth.providers import (
    OAuthConfigError,
    client_credentials_status,
    resolve_client_credentials,
)
from backend.models.access.guests import Guest
from backend.modules.guests.app_grants import AppNotGranted
from backend.modules.guests.identity import invited_guest, normalized_email
from backend.modules.guests.sessions import issue_sign_in_link

#: Lodge's Google app asked only to identify the person.
GOOGLE_GUEST_SIGN_IN = replace(
    GOOGLE_DRIVE_OAUTH,
    key="google_guest_sign_in",
    display_name="Google sign-in",
    scopes=("openid", "email"),
    required_apis=(),
    extra_authorize_params=MappingProxyType({"prompt": "select_account"}),
)
#: The issuer values Google puts in its ID tokens.
GOOGLE_ISSUERS = frozenset({"accounts.google.com", "https://accounts.google.com"})


class GoogleSignInFailed(Exception):
    """Google did not vouch for an address: refused, unverified, or malformed."""


def google_sign_in_available(tenant_id: uuid.UUID | None) -> bool:
    """Whether a Google client is configured for the app's tenant."""
    return client_credentials_status(GOOGLE_GUEST_SIGN_IN, tenant_id) in (
        "ready_tenant_client",
        "ready_deployment_client",
    )


def authorize_url(
    tenant_id: uuid.UUID | None,
    *,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
) -> str:
    """Google's authorization URL; raises ``OAuthConfigError`` without a client."""
    base = build_authorize_url(
        GOOGLE_GUEST_SIGN_IN, redirect_uri, state, code_challenge, tenant_id=tenant_id
    )
    return f"{base}&{urlencode({'nonce': nonce})}"


def verified_google_email(
    tenant_id: uuid.UUID | None,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    nonce: str,
) -> str:
    """The address Google verified for the person who returned ``code``.

    The ID token comes straight from Google's token endpoint over TLS, which is
    how OpenID Connect Core 3.1.3.7 (6) lets a client authenticate its issuer
    in place of the signature. Every claim is still checked: issuer, audience
    (this client), expiry, the nonce sent with the request, and that Google
    verified the address.
    """

    try:
        client_id, _ = resolve_client_credentials(GOOGLE_GUEST_SIGN_IN, tenant_id=tenant_id)
        tokens = exchange_code_for_credentials(
            GOOGLE_GUEST_SIGN_IN, code, code_verifier, redirect_uri, tenant_id=tenant_id
        )
    except (OAuthConfigError, OAuthFlowError) as exc:
        raise GoogleSignInFailed(f"code exchange failed: {exc}") from exc
    id_token = tokens.get("id_token")
    if not isinstance(id_token, str):
        raise GoogleSignInFailed("no ID token in Google's answer")
    claims = _id_token_claims(id_token, client_id=client_id)
    claimed_nonce = claims.get("nonce")
    if not isinstance(claimed_nonce, str) or not hmac.compare_digest(claimed_nonce, nonce):
        raise GoogleSignInFailed("nonce mismatch")
    if claims.get("email_verified") not in (True, "true"):
        raise GoogleSignInFailed("Google has not verified the address")
    email = normalized_email(claims.get("email"))
    if email is None:
        raise GoogleSignInFailed("no usable address")
    domain = email.rsplit("@", 1)[1].lower()
    hosted = claims.get("hd")
    hosted_domain = hosted.strip().lower() if isinstance(hosted, str) and hosted.strip() else None
    if domain not in {"gmail.com", "googlemail.com"} and hosted_domain != domain:
        raise GoogleSignInFailed("Google does not control this email domain")
    return email


def _id_token_claims(id_token: str, *, client_id: str) -> dict[str, Any]:
    try:
        claims = jwt.decode(
            id_token,
            options={
                "verify_signature": False,
                "verify_aud": True,
                "verify_exp": True,
                "verify_iat": True,
                "require": ["iss", "aud", "exp", "iat", "sub", "email"],
            },
            audience=client_id,
            leeway=60,
        )
    except jwt.PyJWTError as exc:
        raise GoogleSignInFailed(f"ID token refused: {exc}") from exc
    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise GoogleSignInFailed("ID token is not from Google")
    return claims


def issue_google_link(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    app_workspace_id: uuid.UUID,
    email: str,
) -> tuple[str, Guest] | None:
    """A single-use link for the invited guest at ``email``, and that guest;
    ``None`` for anyone else.

    A suspended guest, an address never invited, a guest of another tenant and
    a guest not granted this app all get ``None``, so the page answers them alike.
    """

    guest = invited_guest(session, tenant_id=tenant_id, email=email)
    if guest is None:
        return None
    try:
        secret, _expires = issue_sign_in_link(
            session, guest=guest, app_workspace_id=app_workspace_id, method="identity_provider"
        )
    except AppNotGranted:
        return None
    return secret, guest


__all__ = [
    "GOOGLE_GUEST_SIGN_IN",
    "GoogleSignInFailed",
    "authorize_url",
    "google_sign_in_available",
    "issue_google_link",
    "verified_google_email",
]
