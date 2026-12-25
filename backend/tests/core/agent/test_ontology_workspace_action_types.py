from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.permissions import add_member
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def _run(coro):
    return asyncio.run(coro)


def _ontology_workspace(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> OntologyWorkspace:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Operations",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def _conversation(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Operations test",
    )
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(conversation)
    return conversation


def test_control_create_operation_type_uses_existing_validator(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="campaign",
            display_name="Campaign",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "states": [
                    {"name": "draft", "display_name": "Draft"},
                    {"name": "ready", "display_name": "Ready"},
                ],
            },
        )
    )
    db_session.commit()
    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=admin_user.id,
        )
    )

    created = _run(
        tool.execute(
            {
                "action": "create_operation_type",
                "name": "approve_campaign",
                "display_name": "Approve campaign",
                "target_entity_type": "campaign",
                "allowed_source_states": ["draft"],
                "resulting_state": "ready",
                "approval_policy": {"requires_approval": False},
                "side_effect_kind": "email",
                "execution_adapter": "email",
                "adapter_config": {"from_address": "ops@example.com"},
                "effect_schema": {
                    "version": 1,
                    "effects": [{"kind": "update_entity_state", "state": "ready"}],
                },
            }
        )
    )

    assert "error" not in created
    assert created["_provenance"] == {"emitted": True, "records": 2}
    operation_type = created["operation_type"]
    assert operation_type["name"] == "approve_campaign"

    updated = _run(
        tool.execute(
            {
                "action": "update_operation_type",
                "operation_type_id": operation_type["id"],
                "display_name": "Approve campaign email",
            }
        )
    )

    assert "error" not in updated
    assert updated["_provenance"] == {"emitted": True, "records": 2}
    assert updated["operation_type"]["display_name"] == "Approve campaign email"
    assert updated["operation_type"]["adapter_config"] == {"from_address": "ops@example.com"}
    assert updated["operation_type"]["effect_schema"] == operation_type["effect_schema"]

    rejected = _run(
        tool.execute(
            {
                "action": "update_operation_type",
                "operation_type_id": operation_type["id"],
                "target_entity_type": "other_campaign",
            }
        )
    )

    assert "target_entity_type cannot be changed" in rejected["error"]


def test_control_operation_type_mutations_require_project_admin(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=normal_user.id,
        auth_user=auth_user(normal_user),
    )

    result = _run(
        tool.execute(
            {
                "action": "create_operation_type",
                "name": "approve_campaign",
                "display_name": "Approve campaign",
                "target_entity_type": "campaign",
            }
        )
    )

    assert result == {
        "error": (
            "You do not have permission to operate the Data Map control surface in this project"
        )
    }


def test_control_rejects_overlength_text_without_truncation(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )

    result = _run(
        tool.execute(
            {
                "action": "create_entity_type",
                "stratum": "operational",
                "name": "x" * 65,
                "display_name": "Campaign",
            }
        )
    )

    assert result == {"error": "name exceeds 64 characters"}


def test_control_rejects_invalid_workspace_settings_json(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tool = OntologyWorkspaceControlTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
    )

    result = _run(
        tool.execute(
            {
                "action": "update_settings",
                "settings_json": {"invalid": float("nan")},
            }
        )
    )

    assert result == {"error": "settings_json is not valid JSON"}
