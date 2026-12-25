"""Complete conversation transcripts without server-only model replay state."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.goal_snapshot import public_goal
from backend.core.auth.base import AuthUser
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import (
    ConversationWorkspaceTab,
    Message,
)
from backend.modules.assets import AssetKind
from backend.modules.library.transfers.archive_access import ArchiveAccess
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.lineage.bundle.serializers_common import _conversation_message_metadata


def export_conversation(
    session: Session,
    project: uuid.UUID,
    identity: uuid.UUID,
    user: AuthUser,
    base: str,
    writer: ArchiveWriter,
) -> dict[str, Any]:
    access = ArchiveAccess(session, project, user)
    source = access.load(AssetKind.CONVERSATION, identity)
    writer.json(
        base + "/conversation.json",
        {
            name: getattr(source, name)
            for name in (
                "id",
                "project_id",
                "user_id",
                "title",
                "starred",
                "visible_in_chat_list",
                "seeded_from_artifact_id",
                "seeded_workspace_kind",
                "seeded_workspace_id",
                "active_tab_id",
                "agent_plan_state",
                "project_branch_id",
                "origin_api_key_ids",
                "created_at",
                "updated_at",
            )
        },
    )
    messages = session.exec(
        select(Message)
        .where(Message.conversation_id == source.id)
        .order_by(col(Message.created_at), col(Message.id))
        .execution_options(stream_results=True, yield_per=100)
    )
    try:
        writer.rows(
            base + "/messages.json",
            (
                {
                    "id": message.id,
                    "role": message.role,
                    "content": message.content,
                    "created_at": message.created_at,
                    "updated_at": message.updated_at,
                    "project_branch_id": message.project_branch_id,
                    "metadata": _conversation_message_metadata(message.metadata_json),
                }
                for message in messages
            ),
        )
    finally:
        messages.close()
    tabs = session.exec(
        select(ConversationWorkspaceTab)
        .where(ConversationWorkspaceTab.conversation_id == source.id)
        .order_by(col(ConversationWorkspaceTab.opened_at), col(ConversationWorkspaceTab.id))
        .execution_options(stream_results=True, yield_per=100)
    )
    try:
        writer.rows(
            base + "/tabs.json",
            (tab.model_dump() for tab in tabs),
        )
    finally:
        tabs.close()
    goals = session.exec(
        select(ConversationAgentGoal)
        .where(ConversationAgentGoal.conversation_id == source.id)
        .order_by(col(ConversationAgentGoal.created_at), col(ConversationAgentGoal.id))
        .execution_options(stream_results=True, yield_per=100)
    )
    try:
        writer.rows(
            base + "/goals.json",
            ({**goal.model_dump(), **(public_goal(goal) or {})} for goal in goals),
        )
    finally:
        goals.close()
    return access.finish()
