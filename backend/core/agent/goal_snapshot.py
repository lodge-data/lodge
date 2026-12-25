"""Read-only snapshots for durable conversation goals and their active plan."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlmodel import Session, col, select

from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation


def public_goal(
    goal: ConversationAgentGoal | None,
    *,
    plan_state: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if goal is None:
        return None
    remaining_tokens = (
        max(goal.token_budget - goal.tokens_used, 0) if goal.token_budget is not None else None
    )
    snapshot: dict[str, Any] = {
        "id": str(goal.id),
        "objective": goal.objective,
        "status": goal.status,
        "token_budget": goal.token_budget,
        "tokens_used": goal.tokens_used,
        "remaining_tokens": remaining_tokens,
        "time_used_seconds": goal.time_used_seconds,
        "continuation_count": goal.continuation_count,
        "produced_artifacts": list(goal.produced_artifacts or []),
        "progress_message": goal.progress_message,
        "terminal_reason": goal.terminal_reason,
        # What the goal is parked on, and why it last woke. The wake notice
        # is how a resumed turn learns that the awaited job finished and
        # with what outcome instead of having to guess.
        "wait_condition": dict(goal.wait_condition) if goal.wait_condition else None,
        "wait_deadline": goal.wait_deadline.isoformat() if goal.wait_deadline else None,
        "wake_notice": goal.wake_notice,
        "blocker_turn_count": goal.blocker_turn_count,
        "created_at": goal.created_at.isoformat() if goal.created_at else None,
        "updated_at": goal.updated_at.isoformat() if goal.updated_at else None,
        "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
        "blocked_at": goal.blocked_at.isoformat() if goal.blocked_at else None,
        "stopped_at": goal.stopped_at.isoformat() if goal.stopped_at else None,
    }
    if plan_state is not None:
        snapshot["plan_state"] = plan_state
    return snapshot


def load_goal(
    session: Session,
    conversation_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ConversationAgentGoal | None:
    statement = (
        select(ConversationAgentGoal)
        .where(ConversationAgentGoal.conversation_id == conversation_id)
        .order_by(
            col(ConversationAgentGoal.created_at).desc(),
            col(ConversationAgentGoal.id).desc(),
        )
    )
    if for_update:
        statement = statement.with_for_update()
    return session.exec(statement).first()


def active_plan_state(
    conversation: Conversation | None,
    goal: ConversationAgentGoal | None,
) -> dict[str, Any] | None:
    """Return only the plan that belongs to the current goal."""
    if conversation is None or goal is None or not isinstance(conversation.agent_plan_state, dict):
        return None
    state = dict(conversation.agent_plan_state)
    goal_id = str(state.get("goal_id") or "").strip()
    if goal_id:
        return state if goal_id == str(goal.id) else None

    updated_at = state.get("updated_at")
    if not isinstance(updated_at, str) or goal.created_at is None:
        return None
    try:
        plan_updated_at = datetime.fromisoformat(updated_at)
    except ValueError:
        return None
    goal_created_at = goal.created_at
    if plan_updated_at.tzinfo is None:
        plan_updated_at = plan_updated_at.replace(tzinfo=timezone.utc)
    if goal_created_at.tzinfo is None:
        goal_created_at = goal_created_at.replace(tzinfo=timezone.utc)
    return state if plan_updated_at >= goal_created_at else None


def goal_snapshot_for_conversation(
    session: Session,
    conversation_id: uuid.UUID,
) -> dict[str, Any] | None:
    goal = load_goal(session, conversation_id)
    conversation = session.get(Conversation, conversation_id)
    snapshot = public_goal(goal, plan_state=active_plan_state(conversation, goal))
    if snapshot is not None and "plan_state" not in snapshot:
        # This is an authoritative read. Distinguish "there is no current plan" from
        # lightweight goal refreshes that simply do not load conversation plan state.
        snapshot["plan_state"] = None
    return snapshot


def load_agent_goal_state(
    session_factory: Callable[[], Any],
    conversation_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    if conversation_id is None:
        return None
    with session_factory() as session:
        return goal_snapshot_for_conversation(session, conversation_id)


__all__ = [
    "active_plan_state",
    "goal_snapshot_for_conversation",
    "load_agent_goal_state",
    "load_goal",
    "public_goal",
]
