"""Authorized cross-branch conversation lookup for exact runtime controls."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import select

from backend.api.deps import verify_project_access
from backend.core.auth.base import AuthUser
from backend.models.communications.conversations import Conversation


def load_owned_conversation_across_branches(
    session,
    *,
    conversation_id: uuid.UUID,
    actor_id: uuid.UUID,
    user: AuthUser,
) -> Conversation:
    """Find one owned conversation so its recorded branch can be re-entered."""

    conversation = session.exec(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.user_id == actor_id,
        )
        .execution_options(include_all_project_branches=True)
    ).one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    verify_project_access(session, conversation.project_id, user, capability="agent.use")
    return conversation


def bind_conversation_runtime_to_branch(
    session,
    conversation: Conversation,
    branch_id: uuid.UUID | None,
) -> None:
    """Persist the branch where the conversation's next run will execute."""

    if conversation.project_branch_id == branch_id:
        return
    conversation.project_branch_id = branch_id
    session.add(conversation)
    session.commit()


__all__ = ["bind_conversation_runtime_to_branch", "load_owned_conversation_across_branches"]
