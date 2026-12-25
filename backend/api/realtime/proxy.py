"""Pass the browser's collaboration WebSocket to the realtime service.

Stacks with a gateway route ``/realtime-collab`` there. The core Compose stack
publishes only the API, so the API forwards the connection itself when
``LODGE_REALTIME_PROXY_URL`` names the service. The realtime service
authenticates every document from the session token in the first messages, so
this module carries frames and decides nothing.
"""

from __future__ import annotations

import asyncio
import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from backend.api.realtime.origin import REALTIME_PATH
from backend.config import settings

# uvicorn's own limit on a message from the browser.
_MAX_MESSAGE_BYTES = 16 * 1024 * 1024
_TRY_AGAIN_LATER = 1013

router = APIRouter()


@router.websocket(REALTIME_PATH)
async def realtime_proxy(browser: WebSocket) -> None:
    if not settings.realtime_proxy_url:
        await browser.close()
        return
    await browser.accept()
    try:
        async with connect(
            settings.realtime_proxy_url, max_size=_MAX_MESSAGE_BYTES, proxy=None
        ) as service:
            await _relay(browser, service)
    except (OSError, TimeoutError, WebSocketException):
        # The editor reconnects on its own.
        await _close(browser, _TRY_AGAIN_LATER)


async def _relay(browser: WebSocket, service: ClientConnection) -> None:
    """Carry frames both ways until either side closes."""
    tasks = {
        asyncio.create_task(_to_service(browser, service)),
        asyncio.create_task(_to_browser(browser, service)),
    }
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    await _close(browser, service.close_code or 1000)


async def _to_service(browser: WebSocket, service: ClientConnection) -> None:
    with contextlib.suppress(ConnectionClosed, WebSocketDisconnect):
        while True:
            message = await browser.receive()
            if message["type"] == "websocket.disconnect":
                return
            data = message.get("bytes")
            await service.send(message["text"] if data is None else data)


async def _to_browser(browser: WebSocket, service: ClientConnection) -> None:
    with contextlib.suppress(ConnectionClosed, WebSocketDisconnect):
        async for data in service:
            if isinstance(data, str):
                await browser.send_text(data)
            else:
                await browser.send_bytes(data)


async def _close(browser: WebSocket, code: int) -> None:
    # 1005 and 1006 describe a missing close frame and may not be sent in one.
    with contextlib.suppress(RuntimeError, WebSocketDisconnect):
        await browser.close(1011 if code in (1005, 1006) else code)
