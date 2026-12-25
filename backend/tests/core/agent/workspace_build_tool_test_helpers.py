from __future__ import annotations

import asyncio
import uuid

from sqlmodel import Session

from backend.core.agent.workspace_build.tool import BuildWorkspaceAssetTool
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project


def auth_user(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.email,
        is_admin=user.is_admin,
    )


def seed_conversation(session: Session, project: Project, user: User) -> Conversation:
    conv = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=user.id,
        title="Build router",
    )
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv


def make_tool(
    *,
    session_factory,
    conversation: Conversation,
    project: Project,
    user: User,
    active_workspace_id: str | None = None,
    active_workspace_kind: str | None = None,
) -> BuildWorkspaceAssetTool:
    return BuildWorkspaceAssetTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=user.id,
        auth_user=auth_user(user),
        active_workspace_id=active_workspace_id,
        active_workspace_kind=active_workspace_kind,
    )


def run_tool(tool: BuildWorkspaceAssetTool, payload: dict):
    return asyncio.run(tool.execute(payload))
