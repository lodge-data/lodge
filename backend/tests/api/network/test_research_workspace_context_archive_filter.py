"""Archived workflow-automation tabs are filtered from conversation context."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.research.router import _conversation_workspace_context
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.projects.projects import Project
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import _definition_payload
from backend.tests.api.agent.conversation_test_helpers import seed_workflow_automation_tab

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_context_filters_archived_workflow_automation_tab(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    connector: ConnectorConfig,
) -> None:
    """A workflow-automation tab whose backing definition is archived must not
    appear in the conversation context, so the agent does not treat a deleted
    automation as an open/active workspace."""
    payload = _definition_payload(project, connector)
    payload["workspace_kind"] = "workflow_automation"
    payload["name"] = "Archived outreach"
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == 201, created.text
    definition_id = uuid.UUID(created.json()["id"])

    # Archive directly, bypassing delete_definition's tab cleanup so the tab
    # stays open against an archived backing row (the race A2 guards).
    definition = db_session.get(ManagedPipelineDefinition, definition_id)
    definition.archived_at = datetime.now(timezone.utc)
    db_session.add(definition)
    db_session.commit()

    conversation = seed_workflow_automation_tab(
        db_session, project, admin_user, definition_id
    )

    ctx = _conversation_workspace_context(db_session, conversation.id)
    assert ctx.tabs == []
    assert ctx.active_workspace_id is None
    assert ctx.active_workspace_kind is None


def test_context_keeps_live_workflow_automation_tab(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    connector: ConnectorConfig,
) -> None:
    """A live (non-archived) workflow-automation tab stays in the context."""
    payload = _definition_payload(project, connector)
    payload["workspace_kind"] = "workflow_automation"
    payload["name"] = "Live outreach"
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert created.status_code == 201, created.text
    definition_id = uuid.UUID(created.json()["id"])

    conversation = seed_workflow_automation_tab(
        db_session, project, admin_user, definition_id
    )

    ctx = _conversation_workspace_context(db_session, conversation.id)
    assert len(ctx.tabs) == 1
    assert ctx.tabs[0].workspace_id == definition_id
    assert ctx.active_workspace_id == str(definition_id)
    assert ctx.active_workspace_kind == "workflow_automation"
