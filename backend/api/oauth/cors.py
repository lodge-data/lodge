"""Cross-origin access to the cookie-free OAuth endpoints.

Browser-based MCP clients (the MCP Inspector, web IDEs) discover, register
and exchange tokens with ``fetch`` from their own origin. These endpoints
read no cookies and grant nothing without a client's own credentials, so
they answer every origin, without credentials. The consent endpoints, which
use the Lodge session, are not listed and keep the deployment's CORS policy.
``/api/mcp`` is not listed either: it validates ``Origin`` itself.
"""

from __future__ import annotations

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.api.oauth.config import (
    AUTHORIZATION_SERVER_METADATA_PATH,
    PROTECTED_RESOURCE_METADATA_PATH,
    REGISTER_PATH,
    REVOKE_PATH,
    TOKEN_PATH,
)

_EXACT = frozenset({REGISTER_PATH, TOKEN_PATH, REVOKE_PATH})
_PREFIXES = (PROTECTED_RESOURCE_METADATA_PATH, AUTHORIZATION_SERVER_METADATA_PATH)
_ALLOW_HEADERS = "Authorization, Content-Type, MCP-Protocol-Version"


def is_open_oauth_path(path: str) -> bool:
    return path in _EXACT or path.startswith(_PREFIXES)


class OAuthEndpointCorsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_open_oauth_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if "origin" not in headers:
            await self.app(scope, receive, send)
            return
        if scope["method"] == "OPTIONS" and "access-control-request-method" in headers:
            await Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": _ALLOW_HEADERS,
                    "Access-Control-Max-Age": "600",
                },
            )(scope, receive, send)
            return

        async def send_open(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for name in ("access-control-allow-credentials", "access-control-allow-origin"):
                    del response_headers[name]
                response_headers["Access-Control-Allow-Origin"] = "*"
            await send(message)

        await self.app(scope, receive, send_open)


__all__ = ["OAuthEndpointCorsMiddleware", "is_open_oauth_path"]
