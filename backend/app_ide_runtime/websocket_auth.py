"""Continuous authorization checks for established IDE WebSockets."""

from __future__ import annotations

import asyncio
from typing import Protocol


class CookieAuthorizer(Protocol):
    def authorize_cookie(self, session_id: str, cookie_token: str | None) -> bool: ...


async def wait_until_unauthorized(
    store: CookieAuthorizer,
    session_id: str,
    cookie_token: str,
    *,
    interval_seconds: float = 1.0,
) -> None:
    """Return as soon as a connected session loses its authorization lease."""

    while True:
        await asyncio.sleep(interval_seconds)
        if not store.authorize_cookie(session_id, cookie_token):
            return


__all__ = ["wait_until_unauthorized"]
