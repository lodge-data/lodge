from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation, Message
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_conversation import (
    create_conversation as create_agent_node_conversation,
)
from backend.tests.api.agent.conversation_test_helpers import seed_conversation

pytestmark = pytest.mark.integration


def test_chat_list_and_metadata_are_cross_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"chat-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            user_id=admin_user.id,
            title="Cross-branch chat",
        )
        db_session.add(conversation)
        db_session.flush()
        db_session.add(
            Message(
                tenant_id=project.tenant_id,
                conversation_id=conversation.id,
                project_branch_id=branch.id,
                role="user",
                content="keep this conversation visible",
            )
        )
        db_session.commit()

    response = admin_client.get(f"/api/research/conversations?project_id={project.id}")
    assert response.status_code == 200, response.text
    listed = {item["id"]: item for item in response.json()}
    assert str(conversation.id) in listed
    assert listed[str(conversation.id)]["message_count"] == 1

    metadata = admin_client.get(f"/api/research/conversations/{conversation.id}/metadata")
    assert metadata.status_code == 200, metadata.text
    assert metadata.json()["project_branch_id"] == str(branch.id)

    updated = admin_client.patch(
        f"/api/research/conversations/{conversation.id}",
        json={"title": "Edited outside its original branch"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "Edited outside its original branch"


def test_chat_list_excludes_agent_node_conversation_before_manifest_exists(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    user_chat = seed_conversation(db_session, project, admin_user)
    user_chat.title = "User chat"
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Internal agent task",
        goal_prompt="Run inside an automation node.",
        created_by=admin_user.id,
    )
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Automation {uuid.uuid4()}",
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.add(definition)
    db_session.flush()
    internal = create_agent_node_conversation(
        db_session,
        project=project,
        user=admin_user,
        task=task,
        definition_id=definition.id,
    )
    db_session.commit()

    assert internal.visible_in_chat_list is False
    response = admin_client.get(
        f"/api/research/conversations?project_id={project.id}",
    )

    assert response.status_code == 200, response.text
    listed_ids = {item["id"] for item in response.json()}
    assert str(user_chat.id) in listed_ids
    assert str(internal.id) not in listed_ids

    metadata = admin_client.get(f"/api/research/conversations/{internal.id}/metadata")
    assert metadata.status_code == 200, metadata.text
