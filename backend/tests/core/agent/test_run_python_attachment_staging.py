from __future__ import annotations

import asyncio
from contextlib import contextmanager

import pytest
from sqlmodel import Session

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.run_python.tool import RunPythonTool
from backend.core.auth.base import AuthUser
from backend.core.files.persistence import create_file_asset
from backend.models.access.users import User
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def test_admin_context_stages_chat_attachment_larger_than_legacy_limit(
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    project.owner_id = normal_user.id
    db_session.add(project)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Large ZIP staging",
    )
    db_session.add(conversation)
    db_session.flush()
    payload = b"PK\x03\x04" + (b"x" * (25 * 1024 * 1024))
    file_asset = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=admin_user.id,
        data=payload,
        filename="rosters.zip",
        content_type="application/zip",
        name="rosters.zip",
        metadata={"source": "research_chat_upload"},
    )
    db_session.add(
        AgentProjectAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            conversation_id=conversation.id,
            asset_kind="file",
            asset_id=file_asset.id,
            display_name="rosters.zip",
            summary="Uploaded chat attachment",
            metadata_json={"source": "research_chat_upload"},
            created_by=admin_user.id,
        )
    )
    db_session.commit()

    @contextmanager
    def session_factory():
        yield db_session

    caller = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
        tenant_id=project.tenant_id,
    )
    tool = RunPythonTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=caller,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="large-zip",
            turn_index=1,
            user_id=admin_user.id,
        )
    )

    result = asyncio.run(tool.execute({"action": "list_files"}))

    expected_file = {
        "path": "inputs/rosters.zip",
        "size_bytes": len(payload),
    }
    assert result["staged_inputs"] == [
        {
            **expected_file,
            "display_name": "rosters.zip",
            "asset_kind": "file",
        }
    ]
    assert expected_file in result["files"]
