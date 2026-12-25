from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = pytest.mark.integration


def test_document_workspace_open_defers_editor_activation_by_default(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Client readout report",
        content_format="docx",
        materialized_text="Initial report",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )
    activated = run_tool(
        tool,
        {
            "action": "open_workspace",
            "workspace_kind": "document_workspace",
            "workspace_id": str(workspace.id),
            "activate_editor": True,
        },
    )
    assert activated["opened_tab"]["is_active"] is True

    result = run_tool(
        tool,
        {
            "action": "open_workspace",
            "workspace_kind": "document_workspace",
            "workspace_id": str(workspace.id),
            "set_active": True,
        },
    )

    assert result["editor_activation_deferred"] is True
    assert "without activating the Collabora editor" in result["warning"]
    assert result["active_tab_id"] is None
    assert result["opened_tab"]["workspace_kind"] == "document_workspace"
    assert result["opened_tab"]["is_active"] is False


def test_document_workspace_open_can_explicitly_activate_editor(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Editor-ready report",
        content_format="docx",
        materialized_text="Initial report",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "open_workspace",
            "workspace_kind": "document_workspace",
            "workspace_id": str(workspace.id),
            "activate_editor": True,
        },
    )

    assert result.get("editor_activation_deferred") is None
    assert result["active_tab_id"] == result["opened_tab"]["id"]
    assert result["opened_tab"]["is_active"] is True
