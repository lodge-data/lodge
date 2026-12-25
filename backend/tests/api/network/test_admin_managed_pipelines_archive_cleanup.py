"""Workflow-automation workspace cleanup on definition archive."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
)
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.snapshots import WorkspaceSnapshot
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403
from backend.tests.api.agent.conversation_test_helpers import seed_workflow_automation_tab

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_archive_closes_workflow_automation_tabs_and_snapshots(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    connector: ConnectorConfig,
) -> None:
    """Archiving a workflow-automation definition closes its open conversation
    tabs, clears active_tab_id, and drops workspace snapshots so the agent
    cannot keep operating on the deleted automation."""
    payload = _definition_payload(project, connector)
    payload["name"] = "Outreach automation"
    payload["workspace_kind"] = "workflow_automation"
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=payload,
    )
    assert created.status_code == 201, created.text
    definition_id = uuid.UUID(created.json()["id"])

    conversation = seed_workflow_automation_tab(
        db_session, project, admin_user, definition_id
    )
    snapshot = WorkspaceSnapshot(
        workspace_kind="workflow_automation",
        workspace_id=definition_id,
        state={"definition_id": str(definition_id)},
        conversation_id=conversation.id,
        created_by=admin_user.id,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(snapshot)
    db_session.commit()

    response = admin_client.delete(
        f"/api/admin/pipelines/definitions/{definition_id}",
    )
    assert response.status_code == 204, response.text

    db_session.expire_all()
    refreshed_tab = db_session.exec(
        select(ConversationWorkspaceTab).where(
            ConversationWorkspaceTab.conversation_id == conversation.id
        )
    ).one()
    assert refreshed_tab.closed_at is not None
    refreshed_conv = db_session.get(Conversation, conversation.id)
    assert refreshed_conv.active_tab_id is None
    remaining_snapshots = db_session.exec(
        select(WorkspaceSnapshot).where(
            WorkspaceSnapshot.workspace_kind == "workflow_automation",
            WorkspaceSnapshot.workspace_id == definition_id,
        )
    ).all()
    assert remaining_snapshots == []
    archived_definition = db_session.get(ManagedPipelineDefinition, definition_id)
    assert archived_definition is not None
    assert archived_definition.archived_at is not None


def test_archive_leaves_unrelated_workflow_automation_tabs_open(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    connector: ConnectorConfig,
) -> None:
    """Archiving one automation must not close tabs/snapshots for a different
    live automation in the same project."""
    payload = _definition_payload(project, connector)
    payload["workspace_kind"] = "workflow_automation"
    payload["name"] = "Keep me"
    kept = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert kept.status_code == 201, kept.text
    kept_id = uuid.UUID(kept.json()["id"])

    payload["name"] = "Archive me"
    archived = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert archived.status_code == 201, archived.text
    archived_id = uuid.UUID(archived.json()["id"])

    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=admin_user.id,
        title="Multi-automation chat",
    )
    db_session.add(conversation)
    db_session.flush()
    kept_tab = ConversationWorkspaceTab(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        position=0,
        workspace_kind="workflow_automation",
        workspace_id=kept_id,
    )
    db_session.add(kept_tab)
    db_session.flush()
    conversation.active_tab_id = kept_tab.id
    db_session.add(conversation)
    kept_snapshot = WorkspaceSnapshot(
        workspace_kind="workflow_automation",
        workspace_id=kept_id,
        state={"definition_id": str(kept_id)},
        conversation_id=conversation.id,
        created_by=admin_user.id,
        created_at=datetime.now(timezone.utc),
    )
    db_session.add(kept_snapshot)
    db_session.commit()

    response = admin_client.delete(
        f"/api/admin/pipelines/definitions/{archived_id}",
    )
    assert response.status_code == 204, response.text

    db_session.expire_all()
    assert db_session.get(ConversationWorkspaceTab, kept_tab.id).closed_at is None
    assert db_session.get(Conversation, conversation.id).active_tab_id == kept_tab.id
    kept_snapshots = db_session.exec(
        select(WorkspaceSnapshot).where(
            WorkspaceSnapshot.workspace_kind == "workflow_automation",
            WorkspaceSnapshot.workspace_id == kept_id,
        )
    ).all()
    assert len(kept_snapshots) == 1
