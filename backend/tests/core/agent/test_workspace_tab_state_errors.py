"""Coverage for the actionable invalid-workspace_id tab error.

The agent previously dead-ended on ``open_workspace_tab`` with
``workspace_id: ""`` -- the error said only "not a valid UUID" and the
agent retried the same call. The improved error names the expected id
format, the omit-to-create escape hatch, and the currently open tabs.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.workspace_tabs.state import resolve_workspace_id
from backend.core.agent.workspace_tabs.tools import ReadWorkspaceStateTool
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, ConversationWorkspaceTab
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.models.workspaces.snapshots import WorkspaceSnapshot

pytestmark = pytest.mark.integration


def _run(coro):
    return asyncio.run(coro)


def _seed_conversation(session: Session, project: Project, user: User) -> Conversation:
    conv = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=user.id,
        title="Tab error test",
    )
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv


def test_empty_workspace_id_error_lists_open_tabs_and_id_format(
    db_session: Session, project: Project, admin_user: User
) -> None:
    conv = _seed_conversation(db_session, project, admin_user)
    workspace = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="ws",
        kind="sql",
        source_code="select 1",
        inputs=[],
    )
    db_session.add(workspace)
    db_session.flush()
    tab = ConversationWorkspaceTab(
        conversation_id=conv.id,
        position=0,
        workspace_kind="transform",
        workspace_id=workspace.id,
    )
    db_session.add(tab)
    db_session.commit()

    workspace_id, err = resolve_workspace_id(
        db_session,
        conv.id,
        "transform",
        "",
        admin_user.id,
        project.id,
        None,
        None,
    )

    assert workspace_id is None
    assert err is not None
    assert "workspace_id '' is not a valid UUID" in err
    assert "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx" in err
    assert "omit workspace_id entirely to create a new transform workspace" in err
    assert f"transform:{workspace.id}" in err


def test_empty_workspace_id_creates_one_when_none_of_that_kind_is_open(
    db_session: Session, project: Project, admin_user: User
) -> None:
    conv = _seed_conversation(db_session, project, admin_user)

    workspace_id, err = resolve_workspace_id(
        db_session, conv.id, "app", "", admin_user.id, project.id, None, "Cattle"
    )

    assert err is None
    assert workspace_id is not None


def test_invalid_workspace_id_error_reports_no_open_tabs(
    db_session: Session, project: Project, admin_user: User
) -> None:
    conv = _seed_conversation(db_session, project, admin_user)

    workspace_id, err = resolve_workspace_id(
        db_session,
        conv.id,
        "transform",
        "not-a-uuid",
        admin_user.id,
        project.id,
        None,
        None,
    )

    assert workspace_id is None
    assert err is not None
    assert "workspace_id 'not-a-uuid' is not a valid UUID" in err
    assert "Open tabs in this conversation (kind:workspace_id): none" in err


def test_read_workspace_state_defaults_to_active_tab(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = _seed_conversation(db_session, project, admin_user)
    workspace = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name="active transform",
        kind="sql",
        source_code="select 1",
        inputs=[],
    )
    db_session.add(workspace)
    db_session.flush()
    tab = ConversationWorkspaceTab(
        conversation_id=conv.id,
        position=0,
        workspace_kind="transform",
        workspace_id=workspace.id,
    )
    db_session.add(tab)
    db_session.flush()
    conv.active_tab_id = tab.id
    db_session.add(
        WorkspaceSnapshot(
            workspace_kind="transform",
            project_id=project.id,
            workspace_id=workspace.id,
            conversation_id=conv.id,
            state={"version": 7, "active_tab": "source"},
        )
    )
    db_session.add(conv)
    db_session.commit()

    tool = ReadWorkspaceStateTool(
        session_factory,
        conv.id,
        AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=admin_user.is_admin,
            tenant_id=admin_user.tenant_id,
        ),
    )
    assert tool.schema()["parameters"]["required"] == []
    result = _run(tool.execute({}))

    assert result["workspace_kind"] == "transform"
    assert result["workspace_id"] == str(workspace.id)
    assert result["state"] == {"version": 7, "active_tab": "source"}


def test_agent_tools_handle_multiple_data_map_tabs(
    db_session: Session, session_factory, project: Project, admin_user: User
) -> None:
    from backend.core.agent.workspace_tabs.tools import (
        CloseWorkspaceTabTool,
        SwitchActiveWorkspaceTool,
    )

    conv = _seed_conversation(db_session, project, admin_user)
    first = ConversationWorkspaceTab(
        conversation_id=conv.id, position=0, workspace_kind="ontology", workspace_id=project.id
    )
    second = ConversationWorkspaceTab(
        conversation_id=conv.id, position=1, workspace_kind="ontology", workspace_id=project.id
    )
    db_session.add_all([first, second])
    db_session.flush()
    conv.active_tab_id = second.id
    db_session.add(conv)
    db_session.commit()

    read = _run(ReadWorkspaceStateTool(session_factory, conv.id).execute({}))
    assert read["workspace_id"] == str(project.id)
    switched = _run(SwitchActiveWorkspaceTool(session_factory, conv.id).execute(
        {"workspace_id": str(project.id)}
    ))
    assert switched["active_tab_id"] == str(second.id)
    closed = _run(CloseWorkspaceTabTool(session_factory, conv.id).execute(
        {"workspace_id": str(project.id)}
    ))
    assert closed["active_tab_id"] == str(first.id)
