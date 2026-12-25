"""Tell the browser how long the API spent on an app data request.

An app workspace host measures what a visitor waits for end to end. Without a
server figure it cannot say how much of that was the server and how much was
transfer, parsing, or queueing in the browser. ``Server-Timing`` is the
standard header for that split, and the same-origin fetch the host makes can
read it with no CORS exposure.

Only the routes an app reads data through carry it, and only one metric, the
time from the request reaching the application to the response headers being
ready. The value is a duration: no route, user, tenant, query, database, or
host detail, and not on authentication routes, whose timing must stay private.
A published app's reads carry it too: its visitor already sees how long each
read takes, and the header splits that into server and browser time.
"""

from __future__ import annotations

import re
import time

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_APP_DATA_PATH = re.compile(
    r"^/api/(?:"
    r"ontology/|network/|assets/|documents/|tables/|search/assets$|app-workspaces/"
    rf"|projects/{_UUID}/ontology/effective$"
    rf"|projects/{_UUID}/files/{_UUID}/content$"
    # A published app's data reads, never its sign-in or session routes.
    r"|public-apps/[A-Za-z0-9_-]+/(?:ontology/|network/|documents/"
    rf"|projects/{_UUID}/ontology/effective$|admin/entity-types$|value-source$)"
    r")"
)


def carries_server_timing(path: str) -> bool:
    return _APP_DATA_PATH.match(path) is not None


class ServerTimingMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not carries_server_timing(scope["path"]):
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()

        async def send_with_timing(message: Message) -> None:
            if message["type"] == "http.response.start":
                elapsed_ms = (time.perf_counter() - started) * 1000
                headers = MutableHeaders(scope=message)
                headers.append("Server-Timing", f"total;dur={elapsed_ms:.1f}")
            await send(message)

        await self.app(scope, receive, send_with_timing)
