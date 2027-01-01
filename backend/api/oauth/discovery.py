"""OAuth discovery documents for MCP clients.

RFC 9728 protected resource metadata names Lodge as the authorization server
for ``/api/mcp``; RFC 8414 authorization server metadata lists the
endpoints. Both are public and cacheable: they contain only deployment URLs
and the scope vocabulary.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from backend.api.oauth.clients import AUTH_METHODS
from backend.api.oauth.config import (
    AUTHORIZE_PATH,
    REGISTER_PATH,
    REVOKE_PATH,
    TOKEN_PATH,
    WELL_KNOWN_CACHE,
    grantable_scopes,
    issuer,
    mcp_resource_url,
    public_origin,
)

router = APIRouter(tags=["oauth"])


@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
@router.get("/.well-known/oauth-protected-resource/api/mcp", include_in_schema=False)
def protected_resource_metadata(request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "resource": mcp_resource_url(request.headers.get("host")),
            "authorization_servers": [issuer()],
            "scopes_supported": list(grantable_scopes()),
            "bearer_methods_supported": ["header"],
            "resource_name": "Lodge",
            "resource_documentation": f"{public_origin()}/api/public-docs",
        },
        headers=WELL_KNOWN_CACHE,
    )


@router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
def authorization_server_metadata() -> JSONResponse:
    origin = public_origin()
    return JSONResponse(
        {
            "issuer": issuer(),
            "authorization_endpoint": f"{origin}{AUTHORIZE_PATH}",
            "token_endpoint": f"{origin}{TOKEN_PATH}",
            "registration_endpoint": f"{origin}{REGISTER_PATH}",
            "revocation_endpoint": f"{origin}{REVOKE_PATH}",
            "scopes_supported": list(grantable_scopes()),
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": list(AUTH_METHODS),
            "revocation_endpoint_auth_methods_supported": list(AUTH_METHODS),
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": False,
        },
        headers=WELL_KNOWN_CACHE,
    )


__all__ = ["router"]
