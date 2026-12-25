"""Request context used to select an agent's initial working tool set."""

from __future__ import annotations

import uuid

from sqlmodel import col, select

from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation, Message

_ROUTABLE_GOAL_STATUSES = (
    "active",
    "completion_pending",
    "waiting",
    "paused",
    "blocked",
    "usage_limited",
    "budget_limited",
)


def conversation_request_text(
    session_factory,
    *,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
) -> str | None:
    """Load an owned conversation's latest request and durable objective."""
    with session_factory() as session:
        message = session.exec(
            select(Message)
            .join(Conversation, col(Conversation.id) == col(Message.conversation_id))
            .where(
                Message.conversation_id == conversation_id,
                Message.role == "user",
                Conversation.project_id == project_id,
                Conversation.user_id == user_id,
            )
            .order_by(col(Message.created_at).desc())
            .limit(1)
        ).first()
        goal = session.exec(
            select(ConversationAgentGoal)
            .where(
                ConversationAgentGoal.conversation_id == conversation_id,
                ConversationAgentGoal.project_id == project_id,
                ConversationAgentGoal.user_id == user_id,
                col(ConversationAgentGoal.status).in_(_ROUTABLE_GOAL_STATUSES),
            )
            .order_by(col(ConversationAgentGoal.created_at).desc())
            .limit(1)
        ).first()

    parts = [
        text.strip()
        for text in (
            message.content if message is not None else "",
            goal.objective if goal is not None else "",
        )
        if text and text.strip()
    ]
    return "\n".join(parts) or None


__all__ = ["conversation_request_text"]
