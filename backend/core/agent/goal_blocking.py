"""Host-owned pause and blocker-audit transitions for durable goals."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlmodel import Session

from backend.core.agent.goal_snapshot import load_goal
from backend.core.agent.goal_wait import OPERATOR_ENDED_WAIT_NOTICE, release_goal_wait
from backend.models.base import utcnow
from backend.models.communications.agent_goals import ConversationAgentGoal

BLOCKED_TURN_THRESHOLD = 3
BLOCKED_RETRY_DELAY = timedelta(seconds=5)


def audit_blocked_transition(
    session: Session,
    *,
    goal: ConversationAgentGoal,
    turn_number: int,
) -> tuple[ConversationAgentGoal, bool]:
    """Accept blocked after three consecutive turns propose a genuine impasse."""
    turn_key = f"goal-turn:{turn_number}"
    if goal.blocker_last_turn_key != turn_key:
        previous_turn: int | None = None
        prefix = "goal-turn:"
        if (goal.blocker_last_turn_key or "").startswith(prefix):
            try:
                previous_turn = int(str(goal.blocker_last_turn_key)[len(prefix) :])
            except ValueError:
                previous_turn = None
        goal.blocker_turn_count = (
            goal.blocker_turn_count + 1
            if previous_turn is not None and turn_number == previous_turn + 1
            else 1
        )
        goal.blocker_last_turn_key = turn_key
        goal.blocker_signature = None

    blocked = goal.blocker_turn_count >= BLOCKED_TURN_THRESHOLD
    if blocked:
        goal.status = "blocked"
        goal.progress_message = "Goal blocked after three consecutive blocker turns."
        goal.blocked_at = utcnow()
        goal.continuation_not_before = None
    else:
        goal.progress_message = f"Blocker turn {goal.blocker_turn_count}/{BLOCKED_TURN_THRESHOLD}."
        goal.continuation_not_before = utcnow() + BLOCKED_RETRY_DELAY
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal, blocked


def reset_blocker_streak_after_nonblocking_turn(
    goal: ConversationAgentGoal,
) -> None:
    """Reset the audit when the just-finished goal turn did not propose blocked."""
    completed_turn_key = f"goal-turn:{goal.continuation_count}"
    if goal.blocker_last_turn_key == completed_turn_key:
        return
    goal.blocker_turn_count = 0
    goal.blocker_last_turn_key = None
    goal.blocker_signature = None


def pause_active_goal(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    reason: str,
) -> ConversationAgentGoal | None:
    """Pause an active goal when the operator interrupts its current turn."""
    goal = load_goal(session, conversation_id, for_update=True)
    if goal is None or goal.status not in {"active", "completion_pending", "waiting"}:
        return goal
    release_goal_wait(goal, notice=OPERATOR_ENDED_WAIT_NOTICE)
    goal.status = "paused"
    goal.terminal_reason = reason
    goal.progress_message = "Goal paused by the operator."
    goal.continuation_not_before = None
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal


__all__ = [
    "BLOCKED_TURN_THRESHOLD",
    "audit_blocked_transition",
    "pause_active_goal",
    "reset_blocker_streak_after_nonblocking_turn",
]
