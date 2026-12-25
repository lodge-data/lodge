"""Limits a Responses WebSocket connection needs that the socket cannot see.

The provider can hold a connection open while sending nothing: keepalive pings
keep succeeding, so a bare ``async for`` over the socket waits forever. A
turn could wait on one response that never produced an
event, and end only when the provider's 60-minute connection cap closed the
socket. These helpers bound both: a silent stream is abandoned after an idle
interval, and a connection is replaced before the provider's cap closes it.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from websockets.asyncio.client import ClientConnection

# Matches the HTTP transport's read timeout (``AgentLoop`` builds its client
# with ``read=120.0``), so the native and fallback paths give up on a silent
# model after the same interval.
IDLE_EVENT_TIMEOUT_SECONDS = 120.0
# The provider closes a connection after 60 minutes. Replacing it at 45 leaves
# a response started near the end of a connection's life room to finish.
MAX_CONNECTION_AGE_SECONDS = 45 * 60.0


class ResponsesStreamStalled(TimeoutError):
    """The provider sent no event for ``IDLE_EVENT_TIMEOUT_SECONDS``."""


def connection_expired(opened_at: float | None, *, now: float | None = None) -> bool:
    if opened_at is None:
        return False
    current = time.monotonic() if now is None else now
    return current - opened_at >= MAX_CONNECTION_AGE_SECONDS


async def next_event(
    socket: ClientConnection,
    *,
    idle_timeout: float = IDLE_EVENT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Read one event, or raise ``ResponsesStreamStalled`` after silence.

    ``recv`` raises ``ConnectionClosed`` when the socket closes, including a
    clean close before the response completed, so the caller handles every way
    a stream can end without a terminal event in one place.
    """

    try:
        raw = await asyncio.wait_for(socket.recv(), timeout=idle_timeout)
    except TimeoutError as exc:
        raise ResponsesStreamStalled(
            f"Responses stream sent no event for {idle_timeout:.0f} seconds"
        ) from exc
    event = json.loads(raw)
    if not isinstance(event, dict):
        raise RuntimeError("Responses WebSocket sent a non-object event")
    return event


__all__ = [
    "IDLE_EVENT_TIMEOUT_SECONDS",
    "MAX_CONNECTION_AGE_SECONDS",
    "ResponsesStreamStalled",
    "connection_expired",
    "next_event",
]
