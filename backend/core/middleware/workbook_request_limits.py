"""Bound JSON bodies before workbook and app capability routes parse them."""

from __future__ import annotations

import asyncio
import re

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_MAX_BODY_BYTES = 2 * 1024 * 1024
_MAX_CONCURRENT_REQUESTS = 4
_MAX_BODY_MESSAGES = 4096
_ADMISSION_SECONDS = 5
_BODY_SECONDS = 30
_WORKBOOK_ACTION = re.compile(r"^/api/spreadsheet-workspaces/[^/]+/actions/?$")


class _BodyTooLarge(Exception):
    """The body exceeded its byte or fragmentation budget."""


def _bounded_request(scope: Scope) -> bool:
    return (
        scope["type"] == "http"
        and scope["method"] == "POST"
        and (
            scope["path"].rstrip("/") == "/api/app-workspaces/capabilities"
            or _WORKBOOK_ACTION.fullmatch(scope["path"]) is not None
        )
    )


class WorkbookRequestLimitMiddleware:
    """Cap bytes and simultaneous body lifetimes before JSON deserialization."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._slots = asyncio.Semaphore(_MAX_CONCURRENT_REQUESTS)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _bounded_request(scope):
            await self.app(scope, receive, send)
            return

        lengths = [
            value for name, value in scope.get("headers", []) if name.lower() == b"content-length"
        ]
        if len(lengths) > 1 or (lengths and not lengths[0].isdigit()):
            await JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)(
                scope, receive, send
            )
            return
        length = lengths[0].lstrip(b"0") if lengths else b""
        maximum = str(_MAX_BODY_BYTES).encode()
        if len(length) > len(maximum) or (len(length) == len(maximum) and length > maximum):
            await JSONResponse({"detail": "Request body exceeds 2 MiB"}, status_code=413)(
                scope, receive, send
            )
            return
        try:
            async with asyncio.timeout(_ADMISSION_SECONDS):
                await self._slots.acquire()
        except TimeoutError:
            await JSONResponse(
                {"detail": "Too many requests. Try again shortly."},
                status_code=503,
                headers={"Retry-After": "1"},
            )(scope, receive, send)
            return

        try:
            data = bytearray()
            messages = 0
            try:
                async with asyncio.timeout(_BODY_SECONDS):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        messages += 1
                        if messages > _MAX_BODY_MESSAGES:
                            raise _BodyTooLarge
                        chunk = message.get("body", b"")
                        if len(data) + len(chunk) > _MAX_BODY_BYTES:
                            raise _BodyTooLarge
                        data.extend(chunk)
                        if not message.get("more_body", False):
                            break
            except _BodyTooLarge:
                await JSONResponse(
                    {"detail": "Request body exceeds 2 MiB or has too many chunks"}, status_code=413
                )(scope, receive, send)
                return
            except TimeoutError:
                await JSONResponse({"detail": "Request body timed out"}, status_code=408)(
                    scope, receive, send
                )
                return

            replay: Message | None = {
                "type": "http.request",
                "body": bytes(data),
                "more_body": False,
            }
            del data

            async def receive_bounded() -> Message:
                nonlocal replay
                if replay is not None:
                    result, replay = replay, None
                    return result
                return await receive()

            await self.app(scope, receive_bounded, send)
        finally:
            self._slots.release()
