"""Relay trusted nested capability results while a shell tool is running."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable
from contextlib import AbstractContextManager, suppress
from typing import Any

from backend.core.agent.events import AgentEvent


class NestedEvents:
    def __init__(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        self.result: Any = None

    def emit(self, tool: str, call_id: str, result: dict[str, Any]) -> None:
        event = AgentEvent(
            type="tool_result",
            data={"tool": tool, "tool_call_id": call_id, "is_error": False, "result": result},
        )
        self._loop.call_soon_threadsafe(self._queue.put_nowait, event)

    async def run(self, execution: Awaitable[Any]) -> AsyncGenerator[AgentEvent, None]:
        task = asyncio.ensure_future(execution)
        pending_event: asyncio.Task[AgentEvent] | None = None
        try:
            while not task.done():
                pending_event = asyncio.create_task(self._queue.get())
                done, _ = await asyncio.wait(
                    {task, pending_event}, return_when=asyncio.FIRST_COMPLETED
                )
                if pending_event in done:
                    yield pending_event.result()
                else:
                    pending_event.cancel()
                    with suppress(asyncio.CancelledError):
                        await pending_event
                pending_event = None
            # Deliver callbacks scheduled by the broker before the shell returned.
            await asyncio.sleep(0)
            while not self._queue.empty():
                yield self._queue.get_nowait()
            self.result = await task
        finally:
            if pending_event is not None:
                pending_event.cancel()
                with suppress(asyncio.CancelledError):
                    await pending_event
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


async def execute_scoped(execution: Awaitable[Any], scope: AbstractContextManager[Any]) -> Any:
    """Keep the selected branch scoped to the execution task, not the stream consumer."""
    with scope:
        return await execution
