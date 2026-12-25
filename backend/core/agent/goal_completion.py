"""Host-owned resolution of non-terminal goal completion proposals."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Callable

from sqlmodel import col, select

from backend.core.agent.goal_state import (
    mark_goal_complete,
    public_goal,
)
from backend.models.base import utcnow
from backend.models.communications.agent_goals import ConversationAgentGoal


def resolve_pending_goal_completion(
    session_factory: Callable[[], Any],
    *,
    goal_id: uuid.UUID,
    accept: bool,
    final_text: str,
) -> dict[str, Any] | None:
    """Accept a consistent final answer or return the goal to active work."""
    with session_factory() as session:
        goal = session.exec(
            select(ConversationAgentGoal)
            .where(col(ConversationAgentGoal.id) == goal_id)
            .with_for_update()
        ).first()
        if goal is None or goal.status != "completion_pending":
            return public_goal(goal)
        if accept:
            evidence = goal.terminal_reason or "Completion verified by final-answer audit."
            return public_goal(mark_goal_complete(session, goal=goal, reason=evidence))

        goal.status = "active"
        goal.completed_at = None
        goal.terminal_reason = None
        detail = final_text.strip() or "Produced artifacts did not satisfy the objective."
        goal.progress_message = f"Completion rejected: {detail}"
        goal.continuation_not_before = utcnow() + timedelta(minutes=2)
        session.add(goal)
        session.commit()
        session.refresh(goal)
        return public_goal(goal)


__all__ = ["resolve_pending_goal_completion"]
