"""The Sign in with Microsoft round trip: authorize redirect and code exchange.

The flow is written out rather than run through authlib's OpenID client
(``backend/enterprise/auth/oidc``) because that client checks the ID token
against the single issuer in the provider metadata. A multitenant Entra token
carries its own tenant's issuer, which ``validate_signin_id_token`` checks
against the token's ``tid``.

Lodge uses one multitenant Entra app registration through the ``common``
endpoint, which serves work, school and personal Microsoft accounts. The
browser session carries the state, nonce and PKCE verifier between the two
legs, keyed by the caller so the ordinary sign-in and the Microsoft
Marketplace landing page never consume each other's pending sign-in.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from starlette.requests import Request

from backend.config import settings
from backend.core.auth.external_accounts import ExternalSignInError
from backend.core.auth.microsoft.entra_tokens import (
    EntraTokenError,
    MicrosoftIdentity,
    validate_signin_id_token,
)
from backend.core.connectors.oauth.flow import generate_pkce_pair

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
#: OpenID scopes only: Microsoft Marketplace certification allows nothing
#: beyond User.Read at sign-in, and these are covered by User.Read consent.
SCOPES = "openid profile email"
_PENDING_LIFETIME_SECONDS = 10 * 60
_TOKEN_TIMEOUT = httpx.Timeout(15.0)


class MicrosoftSignInError(ExternalSignInError):
    """The Sign in with Microsoft round trip cannot complete; ``code`` is stable."""


def microsoft_signin_enabled() -> bool:
    return bool(settings.microsoft_signin_client_id and settings.microsoft_signin_client_secret)


def microsoft_authorization_url(request: Request, *, redirect_uri: str, session_key: str) -> str:
    """Remember a new pending sign-in in the session and return Microsoft's URL."""
    if not microsoft_signin_enabled():
        raise MicrosoftSignInError("not_configured", "Sign in with Microsoft is not set up.")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = generate_pkce_pair()
    request.session[session_key] = {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "started_at": int(time.time()),
    }
    query = {
        "client_id": settings.microsoft_signin_client_id,
        "response_type": "code",
        "response_mode": "query",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def _pending(request: Request, session_key: str) -> dict[str, Any]:
    pending = request.session.pop(session_key, None)
    started = pending.get("started_at") if isinstance(pending, dict) else None
    if not isinstance(started, int) or time.time() - started > _PENDING_LIFETIME_SECONDS:
        raise MicrosoftSignInError("expired", "The pending sign-in expired or is missing.")
    return pending


async def _exchange_code(code: str, *, redirect_uri: str, verifier: str) -> str:
    form = {
        "client_id": settings.microsoft_signin_client_id,
        "client_secret": settings.microsoft_signin_client_secret,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
        "scope": SCOPES,
    }
    try:
        async with httpx.AsyncClient(timeout=_TOKEN_TIMEOUT) as client:
            response = await client.post(TOKEN_URL, data=form)
    except httpx.HTTPError as exc:
        raise MicrosoftSignInError("unreachable", "Microsoft token endpoint unreachable.") from exc
    try:
        body = response.json()
    except ValueError:
        body = None
    id_token = body.get("id_token") if isinstance(body, dict) else None
    if response.status_code != 200 or not isinstance(id_token, str):
        raise MicrosoftSignInError("incomplete", "Microsoft returned no ID token.")
    return id_token


async def complete_microsoft_signin(
    request: Request, *, redirect_uri: str, session_key: str
) -> MicrosoftIdentity:
    """Finish the round trip that ``microsoft_authorization_url`` started and return the person."""
    pending = _pending(request, session_key)
    params = request.query_params
    if params.get("error"):
        raise MicrosoftSignInError("canceled", "Microsoft returned an error.")
    state = params.get("state") or ""
    if not hmac.compare_digest(state, pending.get("state", "")):
        raise MicrosoftSignInError("state_mismatch", "State does not match the pending sign-in.")
    code = params.get("code")
    if not code:
        raise MicrosoftSignInError("incomplete", "Microsoft returned no code.")
    id_token = await _exchange_code(code, redirect_uri=redirect_uri, verifier=pending["verifier"])
    try:
        return await asyncio.to_thread(
            validate_signin_id_token,
            id_token,
            client_id=settings.microsoft_signin_client_id,
            nonce=pending["nonce"],
        )
    except EntraTokenError as exc:
        logger.warning("Sign in with Microsoft ID token refused: %s", exc)
        raise MicrosoftSignInError("unverifiable", "ID token failed validation.") from exc


__all__ = [
    "MicrosoftSignInError",
    "microsoft_authorization_url",
    "complete_microsoft_signin",
    "microsoft_signin_enabled",
]
