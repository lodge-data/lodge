"""Whether queued work was started by a person who is waiting on it.

A manual connector sync, a pipeline run started from the UI, an upload: a
person clicked something and is watching for the result. Timers, sensors and
sweeps enqueue the same actors with nobody waiting. Shared queues take
interactive work first (``backend.core.runtime.fair_turns``), so a tenant whose
Google Sheet pipelines fire every 16 minutes cannot hold another tenant's
manual sync behind them.

The mark is ambient, like tenant scope: every HTTP request runs inside
``interactive_scope`` and every message it enqueues is stamped with the
deadline below. A worker restores the stamp while it processes the message,
so the follow-up messages of the same chain (the next pipeline advance, the
connector sync a pipeline node starts) keep it. The stamp expires
``INTERACTIVE_WINDOW_SECONDS`` after the request, so a long-lived chain such as
a live stream started by hand does not outrank timers forever.

The stamp only orders turns. It grants no capacity, skips no admission check,
and is never read for authorization.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from backend.core.runtime.fair_turns import BACKGROUND, INTERACTIVE

#: Broker message option carrying the epoch second the interactive mark ends.
OPTION = "interactive_until"

#: How long a request's mark lasts across the chain of work it started.
INTERACTIVE_WINDOW_SECONDS = 3600

_interactive_until: ContextVar[float | None] = ContextVar("lodge_interactive_until", default=None)


def current_interactive_until() -> float | None:
    return _interactive_until.get()


@contextmanager
def interactive_scope() -> Iterator[None]:
    """Mark work enqueued inside the block interactive for the window."""

    token = _interactive_until.set(time.time() + INTERACTIVE_WINDOW_SECONDS)
    try:
        yield
    finally:
        _interactive_until.reset(token)


def restore(options: Mapping[str, Any]) -> None:
    """Adopt a processed message's mark for the work it enqueues (worker side)."""

    _interactive_until.set(_parse_until(options.get(OPTION)))


def clear() -> None:
    _interactive_until.set(None)


def _parse_until(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    # A non-finite stamp would outrank timers forever (or never); treat it as unmarked.
    return float(raw) if math.isfinite(raw) else None


def message_priority(options: Mapping[str, Any], *, now: float | None = None) -> int:
    """``INTERACTIVE`` while the message's mark is live, else ``BACKGROUND``."""

    until = _parse_until(options.get(OPTION))
    current = time.time() if now is None else now
    return INTERACTIVE if until is not None and until > current else BACKGROUND


class InteractiveRequestMiddleware:
    """Pure ASGI middleware: work a request enqueues is interactive."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        with interactive_scope():
            await self.app(scope, receive, send)


__all__ = [
    "INTERACTIVE_WINDOW_SECONDS",
    "OPTION",
    "InteractiveRequestMiddleware",
    "clear",
    "current_interactive_until",
    "interactive_scope",
    "message_priority",
    "restore",
]
