"""Cross-origin access to public apps' routes: the one place their CORS is decided.

Everything under ``/api/public-apps/`` gets its CORS headers here, and routes
set none:

* **External apps** (``/api/public-apps/lapp_...``). A browser app built on the
  SDK calls Lodge from the owner's site with ``Authorization: Bearer <end-user
  token>``, a non-simple header, so the browser asks first (preflight) and then
  reads an answer only when ``Access-Control-Allow-Origin`` names its origin.
  Both are answered for the app's exact allowed origins and nobody else: a
  preflight from an allowed origin gets that origin back with ``GET``, ``POST``
  and the headers the SDK sends; any other preflight gets a 403 that names no
  origin. Responses name the request's origin only when the app allows it and
  vary on ``Origin``.
* **Hosted links** (``exapp_``) and the rest of the prefix: readable from any
  origin (``*``), as they always were; they take no cross-origin token.

Credentials are never allowed (cookies are never part of a public read), and
``ETag``, ``Retry-After`` and ``WWW-Authenticate`` are exposed so an SDK can
revalidate, wait and re-authenticate.

An app's allowed origins are read with one narrow query and kept for
:data:`ORIGINS_TTL_SECONDS`, so a change reaches browsers within that long; the
route itself still checks the app on every request.

This middleware must run outside the deployment's ``CORSMiddleware``, which
would otherwise refuse a preflight from an origin it does not know.
"""

from __future__ import annotations

import asyncio
import threading
import time

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.api.deps import get_session
from backend.core.auth.viewer_principal import PUBLIC_APP_PATH_PREFIX
from backend.modules.public_apps.external_apps import (
    EXTERNAL_APP_ID_PREFIX,
    external_app_origins,
)

ALLOWED_METHODS = "GET, POST"
ALLOWED_HEADERS = "Authorization, Content-Type, If-None-Match, X-Lodge-Visitor"
EXPOSED_HEADERS = "ETag, Retry-After, WWW-Authenticate"
PREFLIGHT_MAX_AGE_SECONDS = 600
ORIGINS_TTL_SECONDS = 10.0
_ORIGINS_CAPACITY = 4096


class _OriginCache:
    """Allowed origins by app id for a few seconds, bounded."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[float, tuple[str, ...]]] = {}
        self._lock = threading.Lock()

    def get(self, app_id: str) -> tuple[str, ...] | None:
        with self._lock:
            entry = self._entries.get(app_id)
        if entry is None or entry[0] < time.monotonic():
            return None
        return entry[1]

    def put(self, app_id: str, origins: tuple[str, ...]) -> None:
        with self._lock:
            if len(self._entries) >= _ORIGINS_CAPACITY:
                self._entries.clear()
            self._entries[app_id] = (time.monotonic() + ORIGINS_TTL_SECONDS, origins)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_origins = _OriginCache()


def _load_origins(app_id: str) -> tuple[str, ...]:
    with get_session() as session:
        return external_app_origins(session, app_id)


async def allowed_origins(app_id: str) -> tuple[str, ...]:
    """The exact web origins an external app allows; none for an unknown or revoked id."""

    cached = _origins.get(app_id)
    if cached is None:
        cached = await asyncio.to_thread(_load_origins, app_id)
        _origins.put(app_id, cached)
    return cached


def _vary_origin(headers: MutableHeaders) -> None:
    current = [part.strip() for part in headers.get("vary", "").split(",") if part.strip()]
    if "origin" not in {part.lower() for part in current}:
        headers["vary"] = ", ".join([*current, "Origin"])


class PublicAppCorsMiddleware:
    """CORS for every public-app route: per app and exact origin for external apps."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith(PUBLIC_APP_PATH_PREFIX):
            await self.app(scope, receive, send)
            return
        app_id = path[len(PUBLIC_APP_PATH_PREFIX) :].split("/", 1)[0]
        external = app_id.startswith(EXTERNAL_APP_ID_PREFIX)
        request_headers = Headers(scope=scope)
        origin = request_headers.get("origin")
        if scope["method"] == "OPTIONS" and "access-control-request-method" in request_headers:
            await self._preflight(scope, receive, send, app_id if external else None, origin)
            return
        # A request with no Origin (a server, a same-origin page) needs no CORS answer.
        allowed = await allowed_origins(app_id) if external and origin else ()

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if message["status"] >= 400:
                    headers["cache-control"] = "no-store"
                for name in ("access-control-allow-origin", "access-control-allow-credentials"):
                    if name in headers:
                        del headers[name]
                if not external:
                    headers["access-control-allow-origin"] = "*"
                    headers["access-control-expose-headers"] = EXPOSED_HEADERS
                elif origin is not None and origin in allowed:
                    headers["access-control-allow-origin"] = origin
                    headers["access-control-expose-headers"] = EXPOSED_HEADERS
                if external:
                    _vary_origin(headers)
            await send(message)

        await self.app(scope, receive, send_with_cors)

    async def _preflight(
        self, scope: Scope, receive: Receive, send: Send, app_id: str | None, origin: str | None
    ) -> None:
        allowed = await allowed_origins(app_id) if app_id is not None and origin else ()
        if origin is None or origin not in allowed:
            response = Response(
                status_code=403, headers={"Vary": "Origin", "Cache-Control": "no-store"}
            )
        else:
            response = Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": ALLOWED_METHODS,
                    "Access-Control-Allow-Headers": ALLOWED_HEADERS,
                    "Access-Control-Max-Age": str(PREFLIGHT_MAX_AGE_SECONDS),
                    "Vary": "Origin",
                },
            )
        await response(scope, receive, send)


def clear_origin_cache() -> None:
    _origins.clear()


__all__ = [
    "ALLOWED_HEADERS",
    "EXPOSED_HEADERS",
    "ORIGINS_TTL_SECONDS",
    "PublicAppCorsMiddleware",
    "allowed_origins",
    "clear_origin_cache",
]
