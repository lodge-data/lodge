"""Run a Lodge API request in-process, exactly as if it arrived over HTTP.

An MCP tool call becomes an ordinary request through the whole application:
every middleware, the router, ``get_current_user`` with the caller's bearer
key, the API-key operation boundary, scopes, project allowlist, tenant and
branch context, rate limits, metering and audit. The MCP layer adds no
authorization of its own.

The request runs in a copy of the caller's context, so nothing the inner
request sets (tenant, principal, API-key origin) leaks back into the MCP
request. Its ``scope["state"]`` is fresh except for ``lodge_channel``, which
marks the request as made through MCP, so routes can record provenance
(``requested_via``) with ``request.state.lodge_channel == "mcp"``. The
marker is set only here, in process; no header can set it. It is never an
authorization input: an MCP request is an API-key request for every rule.

When the MCP client goes away, the inner request is told so. Inside
:func:`watch_caller`, the outer request's ``http.disconnect`` is delivered to
every inner request still running, so ``GatewayDbBudgetMiddleware`` cancels its
statements and rolls its transaction back exactly as it does for a plain HTTP
caller that disconnects. Work a route deliberately detaches from its caller
(``detached_from_caller``) still runs to its recorded end.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from starlette.requests import Request
from starlette.types import ASGIApp, Message

logger = logging.getLogger(__name__)

#: Outer request headers carried into the inner request. Everything else
#: (cookies above all) stays behind: MCP requests authenticate with the
#: bearer key only.
CHANNEL_STATE_KEY = "lodge_channel"
MCP_CHANNEL = "mcp"
_FORWARDED_HEADERS = ("user-agent", "x-forwarded-for", "x-real-ip", "x-correlation-id")
#: ``request.state`` key of the outer request's "caller has gone" event.
_CALLER_GONE_STATE_KEY = "lodge_mcp_caller_gone"


async def _wait_for_disconnect(outer: Request, caller_gone: asyncio.Event) -> None:
    while True:
        message = await outer.receive()
        if message["type"] == "http.disconnect":
            caller_gone.set()
            return


@asynccontextmanager
async def watch_caller(outer: Request) -> AsyncIterator[None]:
    """Deliver the outer caller's disconnect to the inner requests run inside.

    Enter only once the outer body has been read: the watcher reads the outer
    ``receive`` channel, so a body message it took would be lost.
    """

    caller_gone = asyncio.Event()
    setattr(outer.state, _CALLER_GONE_STATE_KEY, caller_gone)
    watcher = asyncio.create_task(_wait_for_disconnect(outer, caller_gone))
    try:
        yield
    finally:
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass
        delattr(outer.state, _CALLER_GONE_STATE_KEY)


async def _until_finished_or_caller_gone(
    finished: asyncio.Event, caller_gone: asyncio.Event | None
) -> None:
    if caller_gone is None:
        await finished.wait()
        return
    waits = [
        asyncio.create_task(finished.wait()),
        asyncio.create_task(caller_gone.wait()),
    ]
    try:
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for wait in waits:
            wait.cancel()


@dataclass(frozen=True)
class InternalResponse:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()


def encode_path(template: str, values: Mapping[str, Any]) -> str:
    """Fill ``{name}`` segments, percent-encoding each value as one segment."""

    path = template
    for name, value in values.items():
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    return path


async def call_lodge(
    outer: Request,
    *,
    method: str,
    path: str,
    authorization: str,
    query: Sequence[tuple[str, str]] = (),
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    content_type: str | None = None,
) -> InternalResponse:
    app: ASGIApp = outer.app
    raw_headers: list[tuple[bytes, bytes]] = [
        (b"host", outer.headers.get("host", "localhost").encode("latin-1")),
        (b"authorization", authorization.encode("latin-1")),
        (b"accept", b"application/json, */*"),
    ]
    for name in _FORWARDED_HEADERS:
        value = outer.headers.get(name)
        if value is not None:
            raw_headers.append((name.encode("latin-1"), value.encode("latin-1")))
    for name, value in (headers or {}).items():
        raw_headers.append((name.lower().encode("latin-1"), value.encode("latin-1")))
    payload = body or b""
    if body is not None:
        raw_headers.append(
            (b"content-type", (content_type or "application/json").encode("latin-1"))
        )
        raw_headers.append((b"content-length", str(len(payload)).encode("latin-1")))

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": outer.url.scheme,
        "path": path,
        "raw_path": path.encode("latin-1"),
        "root_path": "",
        "query_string": urlencode(list(query)).encode("latin-1"),
        "headers": raw_headers,
        "client": outer.scope.get("client"),
        "server": outer.scope.get("server"),
        "state": {CHANNEL_STATE_KEY: MCP_CHANNEL},
        "extensions": {},
    }

    finished = asyncio.Event()
    caller_gone: asyncio.Event | None = getattr(outer.state, _CALLER_GONE_STATE_KEY, None)
    request_sent = False
    status = 500
    response_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def receive() -> Message:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": payload, "more_body": False}
        # Over HTTP the server reports a disconnect when the response is sent
        # or the caller leaves. In process the response finishing is one of
        # those, and the MCP client leaving (seen by ``watch_caller``) the other.
        await _until_finished_or_caller_gone(finished, caller_gone)
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = int(message["status"])
            for key, value in message.get("headers", []):
                response_headers[key.decode("latin-1").lower()] = value.decode("latin-1")
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                finished.set()

    # A task runs in a copy of the current context: the inner request's
    # context changes stay inside it.
    async def run() -> None:
        await app(scope, receive, send)

    try:
        await asyncio.create_task(run())
    except Exception:
        # Starlette's ServerErrorMiddleware sends its 500 and then re-raises
        # so the server can log the error. Over HTTP uvicorn logs and drops
        # it. In process it would escape the tool call and fail the whole
        # MCP request, which clients report as an unresponsive server with
        # no error text. Log it here and hand back the response the route
        # produced, or a 500 when it never finished one.
        logger.exception("MCP tool request %s %s raised", method.upper(), path)
        # Only ``send`` has set ``finished`` before the ``finally`` below, and
        # only on the response's last body chunk.
        if not finished.is_set():
            return InternalResponse(
                status=500,
                headers={"content-type": "text/plain"},
                body=b"Internal Server Error",
            )
    finally:
        finished.set()
    return InternalResponse(status=status, headers=response_headers, body=b"".join(chunks))


__all__ = [
    "CHANNEL_STATE_KEY",
    "MCP_CHANNEL",
    "InternalResponse",
    "call_lodge",
    "encode_path",
    "watch_caller",
]
