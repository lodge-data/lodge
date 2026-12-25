"""Whether an operator's agents still hold a project branch, so a checkout can wait."""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import func
from sqlmodel import col, select

from backend.api.deps import get_session
from backend.api.managed_pipelines.project_branch_contracts import ProjectBranchSwitchLockRead
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation


def owned_branch_conversation_ids(
    session,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    actor_id: uuid.UUID,
) -> list[uuid.UUID]:
    branch_clause = owned_by_clause(Conversation, branch_id)
    return list(
        session.execute(
            select(Conversation.id)
            .where(
                Conversation.project_id == project_id,
                Conversation.user_id == actor_id,
                branch_clause,
            )
            .execution_options(include_all_project_branches=True)
        ).scalars()
    )


def _active_owned_goal_count(
    session,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    actor_id: uuid.UUID,
) -> int:
    branch_clause = owned_by_clause(ConversationAgentGoal, branch_id)
    return int(
        session.execute(
            select(func.count())
            .select_from(ConversationAgentGoal)
            .where(
                ConversationAgentGoal.project_id == project_id,
                ConversationAgentGoal.user_id == actor_id,
                branch_clause,
                col(ConversationAgentGoal.status).in_(("active", "completion_pending")),
            )
            .execution_options(include_all_project_branches=True)
        ).scalar_one()
    )


async def switch_lock_state(
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    actor_id: uuid.UUID,
) -> ProjectBranchSwitchLockRead:
    from backend.api.research.stream import run_manager

    with get_session() as session:
        conversation_ids = owned_branch_conversation_ids(
            session,
            project_id=project_id,
            branch_id=branch_id,
            actor_id=actor_id,
        )
        active_goal_count = _active_owned_goal_count(
            session,
            project_id=project_id,
            branch_id=branch_id,
            actor_id=actor_id,
        )
    active_run_count = sum(
        await asyncio.gather(
            *(run_manager.is_active(conversation_id) for conversation_id in conversation_ids)
        )
    )
    blocked = bool(active_run_count or active_goal_count)
    return ProjectBranchSwitchLockRead(
        blocked=blocked,
        active_run_count=active_run_count,
        active_goal_count=active_goal_count,
        message=(
            "The agent is still stopping. Wait for it to finish before switching branches."
            if blocked
            else None
        ),
    )


__all__ = ["owned_branch_conversation_ids", "switch_lock_state"]
