"""The Sign in with Google round trip: OpenID discovery, authorize, code exchange, ID token.

Google is an ordinary OpenID Connect provider at ``https://accounts.google.com``.
Its endpoints and signing keys come from the discovery document, not from
constants, so a key rotation or endpoint move never needs a release. The
browser session carries the state, nonce and PKCE verifier between the two
legs. The ID token's RS256 signature is checked against Google's published
keys, and the token must be issued by Google, to Lodge's client, for this
sign-in's nonce, with an email Google has verified.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from starlette.requests import Request

from backend.config import settings
from backend.core.auth.external_accounts import ExternalSignInError
from backend.core.connectors.oauth.flow import generate_pkce_pair

logger = logging.getLogger(__name__)

ISSUER = "https://accounts.google.com"
DISCOVERY_URL = f"{ISSUER}/.well-known/openid-configuration"
#: Google's ID tokens name either form of its issuer.
_ACCEPTED_ISSUERS = frozenset({ISSUER, "accounts.google.com"})
SCOPES = "openid email profile"
_PENDING_LIFETIME_SECONDS = 10 * 60
_DISCOVERY_LIFESPAN_SECONDS = 3600
_JWKS_LIFESPAN_SECONDS = 3600
_LEEWAY_SECONDS = 60
_HTTP_TIMEOUT = httpx.Timeout(15.0)


class GoogleSignInError(ExternalSignInError):
    """The Sign in with Google round trip cannot complete; ``code`` is stable."""


#: Addresses Google itself hosts, so a Google account on one owns its mailbox.
_GOOGLE_MAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})

@dataclass(frozen=True)
class GoogleIdentity:
    """A person Google authenticated. ``subject`` is Google's stable ``sub``.

    Only identities whose email Google verified are ever built, so ``email``
    is always one Google vouches for.
    """

    subject: str
    email: str
    display_name: str
    #: The Google Workspace domain the account belongs to (the ``hd`` claim);
    #: None for a consumer Google account.
    hosted_domain: str | None = None

    @property
    def verified_email(self) -> str:
        return self.email

    @property
    def owns_email(self) -> bool:
        """Whether Google controls this address, not merely verified it once.

        A consumer Google account can be registered on any address and keeps
        ``email_verified`` after its owner loses that mailbox (a former
        employee's work address). Google speaks for the mailbox only for its
        own addresses and for a Workspace account on its own domain, so only
        those may link to an existing Lodge account by email.
        """
        domain = self.email.rsplit("@", 1)[1].lower()
        return domain in _GOOGLE_MAIL_DOMAINS or self.hosted_domain == domain


@dataclass(frozen=True)
class _Endpoints:
    authorization: str
    token: str
    jwks_uri: str


def google_signin_enabled() -> bool:
    return bool(settings.google_signin_client_id and settings.google_signin_client_secret)


_cache_lock = threading.Lock()
_endpoints_cache: tuple[float, _Endpoints] | None = None
_jwks_cache: dict[str, tuple[float, jwt.PyJWKSet]] = {}


def _get_json(url: str) -> dict[str, Any]:
    try:
        response = httpx.get(url, timeout=_HTTP_TIMEOUT)
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise GoogleSignInError("unreachable", f"Google could not be reached: {exc}") from exc
    if not isinstance(body, dict):
        raise GoogleSignInError("unreachable", "Google returned an unreadable document.")
    return body


def _https_url(document: dict[str, Any], name: str) -> str:
    value = document.get(name)
    if not isinstance(value, str) or not value.startswith("https://"):
        raise GoogleSignInError("unreachable", f"Google discovery has no https {name}.")
    return value


def _endpoints() -> _Endpoints:
    """Google's endpoints from its discovery document, refreshed hourly."""
    global _endpoints_cache
    with _cache_lock:
        cached = _endpoints_cache
    if cached is not None and time.monotonic() - cached[0] < _DISCOVERY_LIFESPAN_SECONDS:
        return cached[1]
    document = _get_json(DISCOVERY_URL)
    if document.get("issuer") != ISSUER:
        raise GoogleSignInError("unreachable", "Google discovery names another issuer.")
    endpoints = _Endpoints(
        authorization=_https_url(document, "authorization_endpoint"),
        token=_https_url(document, "token_endpoint"),
        jwks_uri=_https_url(document, "jwks_uri"),
    )
    with _cache_lock:
        _endpoints_cache = (time.monotonic(), endpoints)
    return endpoints


def _key_set(jwks_uri: str, *, refresh: bool) -> jwt.PyJWKSet:
    with _cache_lock:
        cached = _jwks_cache.get(jwks_uri)
    fresh = cached is not None and time.monotonic() - cached[0] < _JWKS_LIFESPAN_SECONDS
    if cached is not None and fresh and not refresh:
        return cached[1]
    try:
        key_set = jwt.PyJWKSet.from_dict(_get_json(jwks_uri))
    except jwt.PyJWKSetError as exc:
        raise GoogleSignInError("unverifiable", f"Google signing keys unreadable: {exc}") from exc
    with _cache_lock:
        _jwks_cache[jwks_uri] = (time.monotonic(), key_set)
    return key_set


def _signing_key(token: str, jwks_uri: str) -> Any:
    """The published key the token names, refetching once for a newly rotated key."""
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.InvalidTokenError as exc:
        raise GoogleSignInError("unverifiable", f"Malformed Google ID token: {exc}") from exc
    if not isinstance(kid, str) or not kid:
        raise GoogleSignInError("unverifiable", "Google ID token names no signing key.")
    for refresh in (False, True):
        for key in _key_set(jwks_uri, refresh=refresh).keys:
            if key.key_id == kid:
                return key.key
    raise GoogleSignInError("unverifiable", "Google ID token is signed with an unknown key.")


def validate_id_token(token: str, *, client_id: str, nonce: str, jwks_uri: str) -> GoogleIdentity:
    """The identity in a Sign in with Google ID token issued to ``client_id`` for ``nonce``."""
    try:
        claims = jwt.decode(
            token,
            _signing_key(token, jwks_uri),
            algorithms=["RS256"],
            audience=client_id,
            issuer=_ACCEPTED_ISSUERS,
            leeway=_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
        )
    except jwt.InvalidTokenError as exc:
        raise GoogleSignInError("unverifiable", f"Google ID token rejected: {exc}") from exc
    if claims.get("azp") not in (None, client_id):
        raise GoogleSignInError("unverifiable", "Google ID token was issued to another client.")
    if not hmac.compare_digest(str(claims.get("nonce")), nonce):
        raise GoogleSignInError("unverifiable", "Google ID token nonce does not match.")
    subject = claims.get("sub")
    email = claims.get("email")
    if (
        not isinstance(subject, str)
        or not subject
        or not isinstance(email, str)
        or "@" not in email
    ):
        raise GoogleSignInError("unverifiable", "Google ID token has no subject or email.")
    if claims.get("email_verified") not in (True, "true"):
        raise GoogleSignInError("email_unverified", "Google has not verified this email.")
    email = email.strip().lower()
    name = claims.get("name")
    display_name = name.strip() if isinstance(name, str) and name.strip() else email.split("@")[0]
    hosted_domain = claims.get("hd")
    return GoogleIdentity(
        subject=subject,
        email=email,
        display_name=display_name,
        hosted_domain=hosted_domain.strip().lower()
        if isinstance(hosted_domain, str) and hosted_domain.strip()
        else None,
    )


async def google_authorization_url(request: Request, *, redirect_uri: str, session_key: str) -> str:
    """Remember a new pending sign-in in the session and return Google's URL."""
    if not google_signin_enabled():
        raise GoogleSignInError("not_configured", "Sign in with Google is not set up.")
    endpoints = await asyncio.to_thread(_endpoints)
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
        "client_id": settings.google_signin_client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{endpoints.authorization}?{urlencode(query)}"


def _pending(request: Request, session_key: str) -> dict[str, Any]:
    pending = request.session.pop(session_key, None)
    started = pending.get("started_at") if isinstance(pending, dict) else None
    if not isinstance(started, int) or time.time() - started > _PENDING_LIFETIME_SECONDS:
        raise GoogleSignInError("expired", "The pending sign-in expired or is missing.")
    return pending


async def _exchange_code(token_url: str, code: str, *, redirect_uri: str, verifier: str) -> str:
    form = {
        "client_id": settings.google_signin_client_id,
        "client_secret": settings.google_signin_client_secret,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.post(token_url, data=form)
    except httpx.HTTPError as exc:
        raise GoogleSignInError("unreachable", "Google token endpoint unreachable.") from exc
    try:
        body = response.json()
    except ValueError:
        body = None
    id_token = body.get("id_token") if isinstance(body, dict) else None
    if response.status_code != 200 or not isinstance(id_token, str):
        raise GoogleSignInError("incomplete", "Google returned no ID token.")
    return id_token


async def complete_google_signin(
    request: Request, *, redirect_uri: str, session_key: str
) -> GoogleIdentity:
    """Finish the round trip that ``google_authorization_url`` started and return the person."""
    pending = _pending(request, session_key)
    params = request.query_params
    if params.get("error"):
        raise GoogleSignInError("canceled", "Google returned an error.")
    state = params.get("state") or ""
    if not hmac.compare_digest(state, str(pending.get("state", ""))):
        raise GoogleSignInError("state_mismatch", "State does not match the pending sign-in.")
    code = params.get("code")
    if not code:
        raise GoogleSignInError("incomplete", "Google returned no code.")
    endpoints = await asyncio.to_thread(_endpoints)
    id_token = await _exchange_code(
        endpoints.token, code, redirect_uri=redirect_uri, verifier=pending["verifier"]
    )
    identity = await asyncio.to_thread(
        validate_id_token,
        id_token,
        client_id=settings.google_signin_client_id,
        nonce=pending["nonce"],
        jwks_uri=endpoints.jwks_uri,
    )
    return identity


def reset_caches() -> None:
    """Forget the discovery document and signing keys (configuration changes, tests)."""
    global _endpoints_cache
    with _cache_lock:
        _endpoints_cache = None
        _jwks_cache.clear()


__all__ = [
    "DISCOVERY_URL",
    "ISSUER",
    "SCOPES",
    "GoogleIdentity",
    "GoogleSignInError",
    "complete_google_signin",
    "google_authorization_url",
    "google_signin_enabled",
    "reset_caches",
    "validate_id_token",
]
