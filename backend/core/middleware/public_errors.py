"""Keep raw internal error text out of every JSON answer.

Errors reach people through many fields on many routes: a sync job's
``error_message``, a pipeline step's ``error``, a run event's ``message``, an
``HTTPException`` whose ``detail`` is ``str(exc)``. Rather than trust every
writer and every serializer, this layer checks each finished JSON body once.
A body with no raw markers (the normal case) passes through after one byte
scan. A body with markers is parsed, each raw string under an error key is
replaced by ``public_error_text``, and the body is sent again. Stored rows are
never rewritten, so the raw text stays in the database, and each replaced
string is logged in full with the request path and correlation id.

Streaming bodies (more than one body message) pass through here untouched.
Server-sent events get the same treatment in ``backend/core/io/sse.py``.
"""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.core.public_errors import scrub_json_body


def _is_json(headers: MutableHeaders) -> bool:
    content_type = headers.get("content-type", "").split(";")[0].strip().lower()
    return content_type == "application/json" or content_type.endswith("+json")


class PublicErrorMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        held_start: Message | None = None
        passthrough = False

        async def guarded_send(message: Message) -> None:
            nonlocal held_start, passthrough
            if passthrough:
                await send(message)
                return
            if message["type"] == "http.response.start":
                if _is_json(MutableHeaders(scope=message)):
                    held_start = message
                    return
                passthrough = True
                await send(message)
                return
            if message["type"] != "http.response.body" or held_start is None:
                await send(message)
                return
            start, held_start = held_start, None
            passthrough = True
            if message.get("more_body", False):
                await send(start)
                await send(message)
                return
            replaced = scrub_json_body(message.get("body", b""), source=str(scope.get("path")))
            if replaced is None:
                await send(start)
                await send(message)
                return
            MutableHeaders(scope=start)["content-length"] = str(len(replaced))
            await send(start)
            await send({**message, "body": replaced})

        await self.app(scope, receive, guarded_send)
