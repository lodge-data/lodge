"""The remote MCP endpoint, ``/api/mcp`` (Streamable HTTP, JSON responses).

Authentication is a Lodge API key as a Bearer token: a key issued in
Admin > API Keys (Claude Code with ``--header``), or the short-lived key an
OAuth client receives from ``/api/oauth/token``. Session cookies are ignored,
so a web page cannot drive this endpoint with a signed-in person's session.

The endpoint itself authorizes nothing. It resolves the caller by replaying
``GET /api/auth/me`` with the bearer, and every tool call is replayed as its
own route; both go through ``get_current_user`` and the API-key boundary.
The caller is resolved before the body is read. A client that disconnects
mid-call cancels the tool call's database work, as an HTTP caller would.
A refused key answers 401 with the RFC 9728 ``resource_metadata`` pointer so
an OAuth client knows where to authorize or refresh.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, Response

from backend.api.mcp.asgi_call import call_lodge, watch_caller
from backend.api.mcp.protocol import (
    INVALID_REQUEST,
    PARSE_ERROR,
    SUPPORTED_PROTOCOL_VERSIONS,
    McpCall,
    handle_request,
    is_request,
    rpc_error,
)
from backend.api.mcp.tools import UpstreamUnauthorized
from backend.api.oauth.config import (
    grantable_scopes,
    protected_resource_metadata_url,
    public_origin,
)
from backend.config import settings

router = APIRouter(tags=["mcp"])

_KEY_PREFIX = "exk_"
_MAX_BODY_BYTES = 50 * 1024 * 1024  # nginx's client_max_body_size
_NO_STORE = {"Cache-Control": "no-store"}


def _unauthorized(request: Request, detail: str, *, invalid_token: bool) -> JSONResponse:
    metadata_url = protected_resource_metadata_url(request.headers.get("host"))
    challenge = (
        f'Bearer realm="lodge", resource_metadata="{metadata_url}", '
        f'scope="{" ".join(grantable_scopes())}"'
    )
    if invalid_token:
        challenge += ', error="invalid_token"'
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={"error": "invalid_token" if invalid_token else "unauthorized", "detail": detail},
        headers={**_NO_STORE, "WWW-Authenticate": challenge},
    )


def _origin_allowed(origin: str | None) -> bool:
    """MCP servers must refuse unknown browser origins (DNS-rebinding defence)."""

    if origin is None:
        return True
    allowed = {public_origin(), *(value.rstrip("/") for value in settings.cors_origins)}
    return origin.rstrip("/") in allowed


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token.startswith(_KEY_PREFIX) or len(token) > 256:
        return None
    return token


async def _principal(call: McpCall) -> dict[str, Any] | Response:
    response = await call_lodge(
        call.request, method="GET", path="/api/auth/me", authorization=call.authorization
    )
    if response.status == 401:
        return _unauthorized(
            call.request,
            "The access token is invalid, expired or revoked.",
            invalid_token=True,
        )
    if response.status != 200:
        passthrough = {
            key: value
            for key, value in response.headers.items()
            if key in ("retry-after", "content-type")
        }
        return Response(response.body, status_code=response.status, headers=passthrough)
    return json.loads(response.body)


@router.post("/mcp")
async def mcp_post(request: Request) -> Response:
    if not _origin_allowed(request.headers.get("origin")):
        return JSONResponse(status_code=403, content={"detail": "Origin not allowed"})
    token = _bearer(request)
    if token is None:
        return _unauthorized(
            request,
            "Send a Lodge API key or OAuth access token as a Bearer token.",
            invalid_token="authorization" in request.headers,
        )
    version = request.headers.get("mcp-protocol-version")
    if version is not None and version not in SUPPORTED_PROTOCOL_VERSIONS:
        return JSONResponse(
            status_code=400,
            content=rpc_error(None, INVALID_REQUEST, f"Unsupported MCP-Protocol-Version {version}"),
        )
    call = McpCall(request=request, authorization=f"Bearer {token}")
    # Authenticate before reading the body, so an unauthenticated caller
    # cannot make the server parse a large payload.
    principal = await _principal(call)
    if isinstance(principal, Response):
        return principal
    call.principal = principal
    raw = await request.body()
    if len(raw) > _MAX_BODY_BYTES:
        return JSONResponse(
            status_code=413, content=rpc_error(None, INVALID_REQUEST, "Request is too large")
        )
    try:
        message = json.loads(raw)
    except ValueError:
        return JSONResponse(status_code=400, content=rpc_error(None, PARSE_ERROR, "Parse error"))
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return JSONResponse(
            status_code=400,
            content=rpc_error(None, INVALID_REQUEST, "Send one JSON-RPC 2.0 message per request"),
        )
    if not is_request(message):
        # A notification or a response to the server: acknowledged, no body.
        return Response(status_code=status.HTTP_202_ACCEPTED)
    try:
        # The body is read: from here the outer channel only reports the
        # client leaving, which cancels the tool call's database work.
        async with watch_caller(request):
            body = await handle_request(call, message)
    except UpstreamUnauthorized:
        return _unauthorized(
            request, "The access token is invalid, expired or revoked.", invalid_token=True
        )
    return JSONResponse(body, headers=_NO_STORE)


@router.get("/mcp")
async def mcp_get() -> Response:
    """No server-initiated stream: this server answers each POST directly."""

    return Response(status_code=status.HTTP_405_METHOD_NOT_ALLOWED, headers={"Allow": "POST"})


@router.delete("/mcp")
async def mcp_delete() -> Response:
    """There are no sessions to end."""

    return Response(status_code=status.HTTP_405_METHOD_NOT_ALLOWED, headers={"Allow": "POST"})


__all__ = ["router"]
