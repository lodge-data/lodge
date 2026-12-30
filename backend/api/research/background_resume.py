"""Start a chat's next turn as soon as the work it waits for finishes.

The scheduler sweeps every waiting chat once a minute and is what survives a
restart. This watcher only makes the common case prompt: the process that ran
the turn keeps looking for a while, so the person sees the chat carry on within
seconds instead of a minute or two later.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

WATCH_SECONDS = 2 * 60 * 60
FAST_POLL_SECONDS = 3.0
SLOW_POLL_SECONDS = 15.0
FAST_FOR_SECONDS = 10 * 60

_watchers: dict[uuid.UUID, asyncio.Task] = {}


def continue_after_release(
    conversation_id: uuid.UUID, session_factory: Callable[[], Any]
) -> asyncio.Task:
    """Watch this chat's awaited work in the background. One watcher per chat."""
    previous = _watchers.get(conversation_id)
    if previous is not None and not previous.done():
        previous.cancel()
    task = asyncio.create_task(_watch(conversation_id, session_factory))
    _watchers[conversation_id] = task

    def forget(done: asyncio.Task) -> None:
        if _watchers.get(conversation_id) is done:
            del _watchers[conversation_id]

    task.add_done_callback(forget)
    return task


async def _watch(conversation_id: uuid.UUID, session_factory: Callable[[], Any]) -> None:
    started = time.monotonic()
    while True:
        try:
            waiting = await asyncio.to_thread(resume_if_ready, conversation_id, session_factory)
        except Exception:  # noqa: BLE001 - the scheduler still resumes the chat
            logger.exception("Could not check awaited work (conversation=%s)", conversation_id)
            return
        elapsed = time.monotonic() - started
        if not waiting or elapsed > WATCH_SECONDS:
            return
        await asyncio.sleep(FAST_POLL_SECONDS if elapsed < FAST_FOR_SECONDS else SLOW_POLL_SECONDS)


def resume_if_ready(conversation_id: uuid.UUID, session_factory: Callable[[], Any]) -> bool:
    """Start the next turn if the work is done. True while it still runs."""
    from backend.core.agent.goal_snapshot import load_goal
    from backend.core.agent.goal_wait import AGENT_GOAL_WAITING, sweep_goal_waits
    from backend.workers.agent_goals import enqueue_agent_goal_continuation

    with session_factory() as session:
        sweep_goal_waits(session, conversation_id=conversation_id)
    with session_factory() as session:
        row = load_goal(session, conversation_id)
        if row is None:
            return False
        if row.status == "active" and row.wake_notice is not None:
            enqueue_agent_goal_continuation(row.id)
        return row.status == AGENT_GOAL_WAITING


__all__ = ["continue_after_release", "resume_if_ready"]
