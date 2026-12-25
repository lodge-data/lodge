"""Immediate handoff whenever a durable agent goal remains active."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any


async def enqueue_goal_continuation(
    *,
    conversation_id: uuid.UUID,
    session_factory: Callable[[], Any],
) -> None:
    """Advance the goal turn and enqueue its successor without a recovery delay."""
    from backend.core.agent.goal_state import record_goal_continuation_turn
    from backend.workers.agent_goals import enqueue_agent_goal_continuation

    goal = await asyncio.to_thread(
        record_goal_continuation_turn,
        session_factory,
        conversation_id=conversation_id,
    )
    if not isinstance(goal, dict) or goal.get("status") != "active":
        return
    goal_id = goal.get("id")
    if not isinstance(goal_id, str):
        return
    await asyncio.to_thread(enqueue_agent_goal_continuation, uuid.UUID(goal_id))


__all__ = ["enqueue_goal_continuation"]
