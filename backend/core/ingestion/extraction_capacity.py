"""One shared Codex extraction capacity budget for a connector sync."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import AsyncIterator, Iterator

_capacity: ContextVar[asyncio.Semaphore | None] = ContextVar(
    "codex_extraction_capacity",
    default=None,
)


@contextmanager
def extraction_capacity(limit: int) -> Iterator[None]:
    """Share one semaphore with every document task spawned in this context."""

    token = _capacity.set(asyncio.Semaphore(max(1, limit)))
    try:
        yield
    finally:
        _capacity.reset(token)


def current_extraction_capacity() -> asyncio.Semaphore | None:
    return _capacity.get()


@asynccontextmanager
async def extraction_slot() -> AsyncIterator[None]:
    """Acquire the sync-wide model-call budget when one is configured."""

    limiter = current_extraction_capacity()
    if limiter is None:
        yield
        return
    async with limiter:
        yield
