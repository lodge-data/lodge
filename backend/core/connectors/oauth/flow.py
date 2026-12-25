"""Generic OAuth2 Authorization Code + PKCE flow primitives.

This module implements the provider-agnostic handshake steps:

1. `generate_pkce_pair()` — random verifier + S256 challenge
2. `generate_state()` — CSRF token
3. `build_authorize_url(spec, ...)` — the URL the user is redirected to
4. `exchange_code_for_credentials(spec, ...)` — POST /token with the
   authorization code + verifier to get refresh + access tokens
5. `refresh_access_token(spec, ...)` — POST /token with an existing
   refresh token to get a new access token

The provider-specific bits (endpoints, scopes, client credentials)
come from `OAuthProviderSpec` passed by the caller. Nothing in this
module knows about Google or Microsoft specifically.

We intentionally do NOT use `authlib` or `google-auth-oauthlib`
here. The dance is simple enough that wrapping a full OAuth library
adds more dependency surface than direct `httpx` calls. The one
library we already had (`google-auth-oauthlib.Flow`) is what this
module exists to replace.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import uuid
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.core.connectors.oauth.providers import (
    TENANT_CLIENT_CREDENTIAL_KEY,
    OAuthProviderSpec,
    resolve_client_credentials,
    resolve_endpoints,
)

logger = logging.getLogger(__name__)


class OAuthFlowError(RuntimeError):
    """Raised when the OAuth handshake fails at the HTTP layer.

    Distinct from `OAuthConfigError` (missing client credentials)
    which the caller wants to report as 503 vs. this which is a 400
    from the user's perspective (they did something wrong or the
    provider rejected them).
    """


class OAuthReconnectRequired(OAuthFlowError):
    """The provider rejected a refresh grant; the owner must sign in again."""


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a PKCE code_verifier and its S256 code_challenge.

    RFC 7636 requires the verifier to be 43-128 characters of
    unreserved URL-safe characters. `secrets.token_urlsafe(64)`
    produces ~86 characters (4/3 * 64 rounded) which sits
    comfortably in that range.
    """
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def generate_state() -> str:
    """Return an opaque 43-char state token for CSRF protection.

    The state is stored in the user's session at authorize time and
    compared to the value the provider echoes back on the callback.
    A mismatch means the callback is not a legitimate response to
    our authorize request.
    """
    return secrets.token_urlsafe(32)


def build_authorize_url(
    spec: OAuthProviderSpec,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    *,
    tenant_id: uuid.UUID | str | None = None,
    login_hint: str | None = None,
) -> str:
    """Construct the full `/authorize` URL the user should be sent to.

    ``login_hint`` names the provider account a reconnect expects; providers
    that take a hint preselect it and show their account chooser.

    Raises `OAuthConfigError` (from `resolve_client_credentials`) if
    the provider's client_id is not configured in settings.
    """
    client_id, _ = resolve_client_credentials(spec, tenant_id=tenant_id)
    authorize_base, _ = resolve_endpoints(spec)
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        **spec.extra_authorize_params,
    }
    if login_hint and spec.login_hint_param:
        params[spec.login_hint_param] = login_hint
        if spec.choose_account_prompt:
            params["prompt"] = spec.choose_account_prompt
    if not spec.supports_pkce:
        params.pop("code_challenge", None)
        params.pop("code_challenge_method", None)
    # Most providers expect a space-joined scope string. A handful
    # (notably Notion) grant workspace-wide access via the consent
    # screen and reject `&scope=`. Omit the param entirely when the
    # spec declares no scopes.
    if spec.scopes:
        params["scope"] = " ".join(spec.scopes)
    return f"{authorize_base}?{urlencode(params)}"


def _post_token(url: str, data: dict[str, str], *, basic_auth: bool = False) -> dict[str, Any]:
    """Shared helper: POST form-encoded data to a token endpoint.

    Providers vary in what they accept as a Content-Type, but
    `application/x-www-form-urlencoded` is the standards-mandated
    default per RFC 6749 and both Google and Microsoft accept it.
    """
    data = dict(data)
    auth = None
    if basic_auth:
        auth = httpx.BasicAuth(data.pop("client_id"), data.pop("client_secret"))
    try:
        with httpx.Client(timeout=30.0, auth=auth) as client:
            response = client.post(
                url,
                data=data,
                headers={"Accept": "application/json"},
            )
            if response.status_code >= 400:
                # Providers return an `error` + `error_description`
                # per RFC 6749 §5.2. Surface the description so the
                # caller's 400 is actionable.
                try:
                    error = response.json().get("error")
                except (ValueError, AttributeError):
                    error = None
                if data.get("grant_type") == "refresh_token" and error == "invalid_grant":
                    raise OAuthReconnectRequired("Sign-in expired. Reconnect the account.")
                detail = _extract_error_detail(response)
                raise OAuthFlowError(f"Token endpoint returned {response.status_code}: {detail}")
            body = response.json()
            # Slack answers every request with 200 and reports failure as
            # ``"ok": false`` plus an error code.
            if isinstance(body, dict) and body.get("ok") is False:
                error = str(body.get("error") or "unknown_error")
                if data.get("grant_type") == "refresh_token" and error in (
                    "invalid_refresh_token",
                    "token_revoked",
                    "invalid_grant",
                ):
                    raise OAuthReconnectRequired("Sign-in expired. Reconnect the account.")
                raise OAuthFlowError(f"Token endpoint refused the request: {error}")
            return body
    except httpx.RequestError as exc:
        raise OAuthFlowError(f"Token endpoint unreachable: {exc}") from exc


def _extract_error_detail(response: httpx.Response) -> str:
    """Best-effort extraction of a human-readable provider error."""
    try:
        body = response.json()
        if isinstance(body, dict):
            error = body.get("error") or ""
            desc = body.get("error_description") or ""
            if error and desc:
                return f"{error}: {desc}"
            return str(error or desc or body)[:500]
    except Exception:  # noqa: BLE001 — best-effort parsing
        pass
    return response.text[:500]


def exchange_code_for_credentials(
    spec: OAuthProviderSpec,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    *,
    tenant_id: uuid.UUID | str | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    """Exchange an authorization code for tokens.

    Returns the raw token response dict. Callers typically care
    about `refresh_token` and `access_token`; other fields
    (`expires_in`, `scope`, `token_type`) are provider-specific.
    """
    client_id, client_secret = resolve_client_credentials(spec, tenant_id=tenant_id)
    _, token_url = resolve_endpoints(spec)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
        "code_verifier": code_verifier,
    }
    if not spec.supports_pkce:
        data.pop("code_verifier", None)
    if spec.token_request_includes_state:
        if not state:
            raise OAuthFlowError("Sign-in state missing. Please reconnect.")
        data["state"] = state
    return _post_token(token_url, data, basic_auth=spec.token_auth_basic)


def refresh_access_token(
    spec: OAuthProviderSpec,
    refresh_token: str,
    *,
    tenant_id: uuid.UUID | str | None = None,
) -> dict[str, Any]:
    """Exchange a stored refresh_token for a fresh access_token.

    Called by storage providers (OneDrive, etc.) when an access
    token expires mid-sync. The response includes a new
    `access_token` and `expires_in`; some providers also rotate the
    refresh token, in which case the caller should persist the new
    one.
    """
    client_id, client_secret = resolve_client_credentials(spec, tenant_id=tenant_id)
    _, token_url = resolve_endpoints(spec)
    if spec.refresh_url:
        token_url = spec.refresh_url
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    return _post_token(token_url, data, basic_auth=spec.token_auth_basic)


def access_token_from_credentials(
    spec: OAuthProviderSpec,
    credentials: dict[str, Any],
) -> str:
    """A usable access token from a connector's stored credentials.

    The shared refresh ladder for every consumer of a connected OAuth
    account (source syncs, the Gmail email provider): prefer refreshing
    the stored ``refresh_token``; fall back to a stored ``access_token``
    for credentials that never carried one. Raises
    :class:`OAuthFlowError` when neither path yields a token.
    """
    refresh_token = str(credentials.get("refresh_token") or "").strip()
    if refresh_token:
        token_response = refresh_access_token(
            spec,
            refresh_token,
            tenant_id=credentials.get(TENANT_CLIENT_CREDENTIAL_KEY) or None,
        )
        access_token = str(token_response.get("access_token") or "").strip()
        if access_token:
            return access_token
        raise OAuthFlowError("token refresh returned no access token")
    access_token = str(credentials.get("access_token") or "").strip()
    if access_token:
        return access_token
    raise OAuthFlowError("credentials contain no refresh_token or access_token")
