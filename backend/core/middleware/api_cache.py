"""Keep the browser from answering an API request from its own cache.

An API answer depends on who asks, including whether the request views as
someone (``X-Lodge-View-As``). A response that says nothing about caching
lets the browser keep some answers by default: a ``410`` refusal of an ended
view-as session is one, and the browser then replayed it for the
administrator's own reads of the same address, without asking the server.

So every API response without its own ``Cache-Control`` is kept nowhere
(``no-store``), or revalidated each time when it carries an ``ETag``, and every
API response varies on the view-as header, so an answer kept on purpose for
one viewer is never served to the other.
"""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.modules.permissions.view_as.sessions import HEADER as VIEW_AS_HEADER

_VIEW_AS_VARY = VIEW_AS_HEADER.lower()


def _is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def mark_response(headers: MutableHeaders) -> None:
    """Add the caching rules above to an API response's ``headers``."""
    if "cache-control" not in headers:
        headers["Cache-Control"] = "private, no-cache" if "etag" in headers else "no-store"
    varies = [value.strip().lower() for value in headers.get("vary", "").split(",")]
    if "*" not in varies and _VIEW_AS_VARY not in varies:
        headers.add_vary_header(VIEW_AS_HEADER)


class ApiCacheMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _is_api(scope["path"]):
            await self.app(scope, receive, send)
            return

        async def send_marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                mark_response(MutableHeaders(scope=message))
            await send(message)

        await self.app(scope, receive, send_marked)
