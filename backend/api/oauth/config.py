"""Where Lodge's authorization server and MCP resource live, and what they grant."""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache
from urllib.parse import urlsplit

from backend.api.public_contract import public_operations
from backend.config import settings
from backend.core.auth.scopes import KNOWN_SCOPES, SCOPE_CATALOG

MCP_PATH = "/api/mcp"
AUTHORIZE_PATH = "/api/oauth/authorize"
TOKEN_PATH = "/api/oauth/token"
REGISTER_PATH = "/api/oauth/register"
REVOKE_PATH = "/api/oauth/revoke"
CONSENT_PAGE_PATH = "/oauth/authorize"
PROTECTED_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"
# Public /.well-known/ documents: deployment facts only, safe to cache briefly.
WELL_KNOWN_CACHE = {"Cache-Control": "public, max-age=300"}

ACCESS_TOKEN_LIFETIME = timedelta(hours=1)
REFRESH_TOKEN_LIFETIME = timedelta(days=30)
AUTHORIZATION_CODE_LIFETIME = timedelta(minutes=5)
CONSENT_TOKEN_LIFETIME = timedelta(minutes=15)


def public_origin() -> str:
    """The origin people and clients reach Lodge at, without a trailing slash.

    Taken from configuration rather than the request's Host header, so a
    forged Host cannot rewrite the issuer, endpoints or resource that
    clients validate against each other.
    """

    origin = (settings.frontend_url or "").strip() or settings.cors_origins[0]
    return origin.rstrip("/")


def issuer() -> str:
    return public_origin()


def _mcp_origins() -> tuple[str, ...]:
    """Every configured origin the MCP endpoint answers at, the public one first."""

    return (public_origin(), *(origin.rstrip("/") for origin in settings.cors_origins))


def _mcp_origin(host: str | None) -> str:
    """The configured origin ``host`` names, or the public origin.

    Clients refuse metadata whose resource is on another origin than the URL
    they were given, so an earlier domain or ``localhost`` must be named back.
    Only configured origins are: an unknown Host still gets the public one.
    """

    wanted = (host or "").lower()
    return next(
        (origin for origin in _mcp_origins() if urlsplit(origin).netloc.lower() == wanted),
        public_origin(),
    )


def mcp_resource_url(host: str | None = None) -> str:
    return f"{_mcp_origin(host)}{MCP_PATH}"


def protected_resource_metadata_url(host: str | None = None) -> str:
    return f"{_mcp_origin(host)}{PROTECTED_RESOURCE_METADATA_PATH}{MCP_PATH}"


def resource_matches(value: str) -> bool:
    """Whether an RFC 8707 ``resource`` names this MCP endpoint."""

    return value.rstrip("/") in {f"{origin}{MCP_PATH}" for origin in _mcp_origins()}


@lru_cache(maxsize=1)
def grantable_scopes() -> tuple[str, ...]:
    """Scopes an OAuth client can be granted, in catalog order.

    Exactly the scopes some public operation requires, because a key can call
    nothing else. That includes ``merge:branches``: a scope only narrows what
    the person's own role allows, so merging into Main through a connection
    still needs the role that may merge in Lodge.
    """

    used = {scope for operation in public_operations() for scope in operation["scopes"]}
    unknown = sorted(used - KNOWN_SCOPES)
    if unknown:
        raise RuntimeError(f"Public API manifest names unknown scopes: {unknown}")
    return tuple(scope.name for scope in SCOPE_CATALOG if scope.name in used)


def scope_descriptions() -> dict[str, str]:
    return {scope.name: scope.description for scope in SCOPE_CATALOG}


__all__ = [
    "ACCESS_TOKEN_LIFETIME",
    "AUTHORIZATION_CODE_LIFETIME",
    "AUTHORIZATION_SERVER_METADATA_PATH",
    "AUTHORIZE_PATH",
    "CONSENT_PAGE_PATH",
    "CONSENT_TOKEN_LIFETIME",
    "MCP_PATH",
    "PROTECTED_RESOURCE_METADATA_PATH",
    "REFRESH_TOKEN_LIFETIME",
    "REGISTER_PATH",
    "REVOKE_PATH",
    "TOKEN_PATH",
    "WELL_KNOWN_CACHE",
    "grantable_scopes",
    "issuer",
    "mcp_resource_url",
    "protected_resource_metadata_url",
    "public_origin",
    "resource_matches",
    "scope_descriptions",
]
