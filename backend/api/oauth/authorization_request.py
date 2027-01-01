"""Validating an authorization request and carrying it through consent.

The browser arrives at ``/api/oauth/authorize`` with the client's request.
Lodge validates it, sends the person to the consent page, and the page asks
for the same request again (signed in) to show what is being approved.

The consent page receives a consent token: the validated request, the
signed-in person's id and organization, and an expiry, signed with Lodge's
authentication key and typed ``oauth_consent`` so no session token can stand in for it. The
approval must present that token. A cross-site page cannot read it (the
context response is not readable cross-origin), so it cannot forge an
approval, and the approval cannot change the request it was issued for:
client, redirect URI, PKCE challenge, resource and the scopes offered all
come from the signed token, never from the approval body.
"""

from __future__ import annotations

import base64
import hashlib
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass

from sqlmodel import Session

from backend.api.oauth.clients import load_client, redirect_uri_registered
from backend.api.oauth.config import (
    CONSENT_TOKEN_LIFETIME,
    grantable_scopes,
    mcp_resource_url,
    resource_matches,
)
from backend.core.auth.scopes import KNOWN_SCOPES
from backend.core.auth.tokens import create_auth_token, decode_auth_token

_PKCE_CHALLENGE_LENGTH = 43  # base64url(SHA-256) without padding
PKCE_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_MAX_STATE_LENGTH = 2000
_CONSENT_TOKEN_TYPE = "oauth_consent"


class UnredirectableError(Exception):
    """The client or redirect URI is unknown: never redirect, show the person."""


class RedirectableError(Exception):
    """A request error reported to the client at its verified redirect URI."""

    def __init__(self, error: str, description: str, redirect_uri: str, state: str | None) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.redirect_uri = redirect_uri
        self.state = state


@dataclass(frozen=True)
class AuthorizationRequest:
    client_id: str
    client_name: str
    redirect_uri: str
    code_challenge: str
    scopes: tuple[str, ...]
    resource: str
    state: str | None


def validate_authorization_request(
    session: Session, params: Mapping[str, str]
) -> AuthorizationRequest:
    """Validate the client's request in the order RFC 6749 section 4.1.2.1 requires."""

    client = load_client(session, params.get("client_id"))
    if client is None:
        raise UnredirectableError(
            "This app is not registered with Lodge. Reconnect it and try again."
        )
    redirect_uri = params.get("redirect_uri")
    if redirect_uri is None and len(client.redirect_uris) == 1:
        redirect_uri = client.redirect_uris[0]
    if redirect_uri is None or not redirect_uri_registered(redirect_uri, client.redirect_uris):
        raise UnredirectableError("The app sent a return address it did not register with Lodge.")
    state = params.get("state")
    if state is not None and len(state) > _MAX_STATE_LENGTH:
        raise UnredirectableError("The app sent a state value that is too long.")

    def fail(error: str, description: str) -> RedirectableError:
        return RedirectableError(error, description, redirect_uri, state)

    if params.get("response_type") != "code":
        raise fail("unsupported_response_type", "Only response_type=code is supported")
    challenge = params.get("code_challenge") or ""
    if params.get("code_challenge_method") != "S256":
        raise fail("invalid_request", "PKCE with code_challenge_method=S256 is required")
    if len(challenge) != _PKCE_CHALLENGE_LENGTH or not set(challenge) <= PKCE_ALPHABET:
        raise fail("invalid_request", "code_challenge must be a base64url SHA-256 digest")
    resource = params.get("resource")
    if resource is not None and not resource_matches(resource):
        raise fail("invalid_target", "resource must name this Lodge MCP endpoint")
    raw_scope = params.get("scope")
    offered = grantable_scopes()
    if raw_scope is None or not raw_scope.strip():
        scopes = offered
    else:
        requested = set(raw_scope.split())
        unknown = sorted(requested - KNOWN_SCOPES)
        if unknown:
            raise fail("invalid_scope", f"Unknown scopes: {' '.join(unknown)}")
        not_offered = sorted(requested - set(offered))
        if not_offered:
            raise fail(
                "invalid_scope",
                f"These scopes cannot be granted to an app: {' '.join(not_offered)}",
            )
        scopes = ordered_subset(requested, offered)
    return AuthorizationRequest(
        client_id=client.client_id,
        client_name=client.client_name,
        redirect_uri=redirect_uri,
        code_challenge=challenge,
        scopes=scopes,
        resource=resource.rstrip("/") if resource is not None else mcp_resource_url(),
        state=state,
    )


def ordered_subset(requested: Iterable[str], allowed: Iterable[str]) -> tuple[str, ...]:
    """``requested`` scopes in ``allowed`` order; callers check it is a subset."""

    wanted = set(requested)
    return tuple(scope for scope in allowed if scope in wanted)


def s256_challenge(verifier: str) -> str:
    """The PKCE S256 code challenge for ``verifier`` (RFC 7636 section 4.2)."""

    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def sign_consent(
    request: AuthorizationRequest, *, user_id: str, tenant_id: uuid.UUID | None
) -> str:
    """A signed, expiring consent token, typed so no other Lodge token can stand in for it."""

    payload = {
        "type": _CONSENT_TOKEN_TYPE,
        "sub": user_id,
        "tenant": str(tenant_id) if tenant_id else None,
        "req": {**asdict(request), "scopes": list(request.scopes)},
    }
    return create_auth_token(payload, CONSENT_TOKEN_LIFETIME)


def verify_consent(
    token: str, *, user_id: str, tenant_id: uuid.UUID | None
) -> AuthorizationRequest:
    """The request a consent token was issued for, or ``ValueError``."""

    payload = decode_auth_token(token) if isinstance(token, str) and len(token) <= 16_384 else None
    if payload is None or payload.get("type") != _CONSENT_TOKEN_TYPE:
        raise ValueError("The approval is not valid or has expired. Start again from the app.")
    if payload.get("sub") != user_id:
        raise ValueError("The approval was started by a different Lodge account.")
    # The page named the organization being approved; another tab may have
    # switched the browser to a different one since.
    if payload.get("tenant") != (str(tenant_id) if tenant_id else None):
        raise ValueError("You switched organizations. Reload this page to approve the app.")
    req = payload["req"]
    return AuthorizationRequest(**{**req, "scopes": tuple(req["scopes"])})


__all__ = [
    "AuthorizationRequest",
    "RedirectableError",
    "PKCE_ALPHABET",
    "UnredirectableError",
    "ordered_subset",
    "s256_challenge",
    "sign_consent",
    "validate_authorization_request",
    "verify_consent",
]
