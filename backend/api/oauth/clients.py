"""Dynamic client registration (RFC 7591) and client authentication.

Registration is open, as the MCP authorization spec expects, and grants
nothing by itself: a client only gains access when a signed-in person
approves it for a project. What registration must get right is the redirect
URI, because that is where authorization codes are sent. Lodge accepts only
exact URIs of three shapes (OAuth 2.1, and RFC 8252 for native apps):

* ``https://host/...`` for web clients (Claude.ai, ChatGPT);
* ``http://localhost``, ``http://127.0.0.1`` or ``http://[::1]`` with a
  port, for CLI clients that listen on a loopback port (Claude Code);
* a private-use scheme in reverse-DNS form such as ``com.example.app:/cb``.

No URI may carry a fragment or user information, and the authorize request
must repeat a registered URI exactly, except that a loopback URI matches on
any port (RFC 8252 section 7.3): a CLI client listens on whatever port is free
each time it signs in. Lodge never fetches any client URL, so
registration opens no server-side request path.
"""

from __future__ import annotations

import base64
import hmac
import re
from typing import Any
from urllib.parse import unquote, urlsplit

from sqlmodel import Session, select

from backend.api.oauth.errors import OAuthError
from backend.core.security.tokens import generate_plaintext, hash_token
from backend.models.access.oauth import OAuthClient

AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
_PRIVATE_SCHEME = re.compile(r"[a-z][a-z0-9+-]*(\.[a-z0-9+-]+)+")
_ILLEGAL_URI_CHARS = set(' <>"\\^`{|}')
_MAX_REDIRECT_URIS = 10
_MAX_URI_LENGTH = 2000
_MAX_NAME_LENGTH = 200
_ECHOED_URL_FIELDS = ("client_uri", "logo_uri", "policy_uri", "tos_uri")


def redirect_uri_problem(uri: Any) -> str | None:
    """Why ``uri`` cannot be a redirect URI, or ``None`` when it can."""

    if not isinstance(uri, str) or not uri or len(uri) > _MAX_URI_LENGTH:
        return "must be a non-empty string of at most 2000 characters"
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F or ch in _ILLEGAL_URI_CHARS for ch in uri):
        return "contains whitespace or characters that are not allowed in a URI"
    if "#" in uri:
        return "must not contain a fragment"
    try:
        parts = urlsplit(uri)
        hostname = parts.hostname
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return "is not a valid URI"
    scheme = parts.scheme.lower()
    if scheme in ("https", "http"):
        if "@" in parts.netloc or not hostname or "%" in parts.netloc:
            return "must name a host without user information or escapes"
        if scheme == "http" and hostname not in _LOOPBACK_HOSTS:
            return "may use http only for a loopback address (localhost, 127.0.0.1 or [::1])"
        return None
    if _PRIVATE_SCHEME.fullmatch(scheme):
        if parts.netloc:
            return "with a private-use scheme must not name a host"
        return None
    return "must use https, a loopback http address, or a reverse-DNS private-use scheme"


def _loopback_target(uri: Any) -> tuple[str, str] | None:
    """The path and query of a loopback ``http`` URI, or ``None`` for any other URI."""

    if not isinstance(uri, str):
        return None
    parts = urlsplit(uri)
    if parts.scheme != "http" or parts.hostname not in _LOOPBACK_HOSTS:
        return None
    return parts.path or "/", parts.query


def redirect_uri_registered(uri: Any, registered: list[str]) -> bool:
    """Whether ``uri`` is a redirect URI the client registered.

    Exact, except on loopback: there the port and the loopback name
    (localhost, 127.0.0.1, [::1]) may differ, because the code goes to the
    person's own machine whatever port the client listens on.
    """

    if uri in registered:
        return True
    if redirect_uri_problem(uri) is not None:
        return False
    target = _loopback_target(uri)
    return target is not None and any(_loopback_target(item) == target for item in registered)


def _optional_https_url(metadata: dict[str, Any], field: str) -> str | None:
    value = metadata.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > _MAX_URI_LENGTH:
        raise OAuthError("invalid_client_metadata", f"{field} must be a URL string")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise OAuthError("invalid_client_metadata", f"{field} must be an https URL") from exc
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
        raise OAuthError("invalid_client_metadata", f"{field} must be an https URL")
    return value


def _client_name(metadata: dict[str, Any], redirect_uris: list[str]) -> str:
    name = metadata.get("client_name")
    if name is None:
        parts = urlsplit(redirect_uris[0])
        return f"Client at {parts.hostname or parts.scheme}"[:_MAX_NAME_LENGTH]
    if not isinstance(name, str) or not name.strip():
        raise OAuthError("invalid_client_metadata", "client_name must be a non-empty string")
    cleaned = " ".join(name.split())
    if len(cleaned) > _MAX_NAME_LENGTH:
        raise OAuthError("invalid_client_metadata", "client_name must be at most 200 characters")
    return cleaned


def _validated_list(
    metadata: dict[str, Any], field: str, allowed: set[str], default: list[str]
) -> list[str]:
    value = metadata.get(field, default)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise OAuthError("invalid_client_metadata", f"{field} must be a list of strings")
    unsupported = sorted(set(value) - allowed)
    if unsupported:
        raise OAuthError("invalid_client_metadata", f"{field} has unsupported values {unsupported}")
    return value


def _redirect_uris(metadata: dict[str, Any]) -> list[str]:
    redirect_uris = metadata.get("redirect_uris")
    if (
        not isinstance(redirect_uris, list)
        or not redirect_uris
        or len(redirect_uris) > _MAX_REDIRECT_URIS
    ):
        raise OAuthError(
            "invalid_redirect_uri", "redirect_uris must list between 1 and 10 redirect URIs"
        )
    for uri in redirect_uris:
        problem = redirect_uri_problem(uri)
        if problem is not None:
            raise OAuthError("invalid_redirect_uri", f"Redirect URI {uri!r} {problem}")
    return list(redirect_uris)


def register_client(session: Session, metadata: Any) -> tuple[OAuthClient, str | None]:
    """Validate RFC 7591 metadata and store the client. Returns the secret once."""

    if not isinstance(metadata, dict):
        raise OAuthError("invalid_client_metadata", "The registration body must be a JSON object")
    redirect_uris = _redirect_uris(metadata)
    method = metadata.get("token_endpoint_auth_method", "client_secret_basic")
    if method not in AUTH_METHODS:
        raise OAuthError(
            "invalid_client_metadata",
            f"token_endpoint_auth_method must be one of {list(AUTH_METHODS)}",
        )
    grant_types = _validated_list(
        metadata, "grant_types", {"authorization_code", "refresh_token"}, ["authorization_code"]
    )
    if "authorization_code" not in grant_types:
        raise OAuthError("invalid_client_metadata", "grant_types must include authorization_code")
    response_types = _validated_list(metadata, "response_types", {"code"}, ["code"])
    name = _client_name(metadata, redirect_uris)
    registration: dict[str, Any] = {
        "client_name": name,
        "redirect_uris": redirect_uris,
        "grant_types": grant_types,
        "response_types": response_types,
        "token_endpoint_auth_method": method,
    }
    for field in _ECHOED_URL_FIELDS:
        url = _optional_https_url(metadata, field)
        if url is not None:
            registration[field] = url
    secret = None if method == "none" else generate_plaintext(prefix="lcs_", random_bytes=32)
    client = OAuthClient(
        client_id=generate_plaintext(prefix="lmc_", random_bytes=16),
        client_secret_hash=hash_token(secret) if secret else None,
        client_name=name,
        redirect_uris=redirect_uris,
        token_endpoint_auth_method=method,
        registration=registration,
    )
    session.add(client)
    session.flush()
    return client, secret


def load_client(session: Session, client_id: Any) -> OAuthClient | None:
    if not isinstance(client_id, str) or not client_id or len(client_id) > 64:
        return None
    return session.scalars(select(OAuthClient).where(OAuthClient.client_id == client_id)).first()


def _invalid_client(description: str) -> OAuthError:
    return OAuthError("invalid_client", description, status_code=401)


def _basic_credentials(authorization: str | None) -> tuple[str, str] | None:
    if not authorization or not authorization.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(authorization[6:].strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise _invalid_client("Malformed Basic credentials") from exc
    client_id, sep, secret = decoded.partition(":")
    if not sep:
        raise _invalid_client("Malformed Basic credentials")
    # RFC 6749 section 2.3.1: both parts are form-urlencoded before encoding.
    return unquote(client_id.replace("+", " ")), unquote(secret.replace("+", " "))


def authenticate_client(
    session: Session, form: dict[str, str], authorization: str | None
) -> OAuthClient:
    """The calling client, authenticated by the method it registered."""

    basic = _basic_credentials(authorization)
    client = load_client(session, basic[0] if basic else form.get("client_id"))
    if client is None:
        raise _invalid_client("Unknown client")
    if basic is not None and form.get("client_id") not in (None, client.client_id):
        raise _invalid_client("client_id does not match the credentials")
    method = client.token_endpoint_auth_method
    if method == "none":
        if basic is not None or form.get("client_secret"):
            raise _invalid_client("This client is registered without a secret")
        return client
    if method == "client_secret_basic" and basic is None:
        raise _invalid_client("This client must authenticate with HTTP Basic")
    if method == "client_secret_post" and basic is not None:
        raise _invalid_client("This client must send client_secret in the request body")
    supplied = basic[1] if basic else form.get("client_secret")
    if (
        not supplied
        or client.client_secret_hash is None
        or not hmac.compare_digest(hash_token(supplied), client.client_secret_hash)
    ):
        raise _invalid_client("Client authentication failed")
    return client


def registration_response(client: OAuthClient, secret: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {
        **client.registration,
        "client_id": client.client_id,
        "client_id_issued_at": int(client.created_at.timestamp()),
    }
    if secret is not None:
        body["client_secret"] = secret
        body["client_secret_expires_at"] = 0
    return body


__all__ = [
    "AUTH_METHODS",
    "authenticate_client",
    "load_client",
    "redirect_uri_problem",
    "register_client",
    "registration_response",
]
