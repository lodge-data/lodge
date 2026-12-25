from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.pipelines.schemas import ManagedPipelineDefinitionCreate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.tests.api.agent.conversation_test_helpers import auth_headers

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _definition(
    db_session: Session,
    project: Project,
    admin_user: User,
    *,
    name: str = "Audit automation",
):
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name=name,
            description="Automation Builder open test",
            # A row is only openable as an automation workspace when it is
            # stamped as one at creation (a guard blocks normal
            # managed pipelines). The Automation Builder create path stamps
            # this; the fixture must too to represent a real automation.
            workspace_kind="workflow_automation",
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    return definition


def test_admin_opens_workflow_automation_as_seeded_workspace_tab(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = _definition(db_session, project, admin_user)

    opened = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(definition.id),
            "title": definition.name,
        },
    )

    assert opened.status_code == 201, opened.text
    conversation = opened.json()
    assert conversation["project_id"] == str(project.id)
    assert conversation["seeded_workspace_kind"] == "workflow_automation"
    assert conversation["seeded_workspace_id"] == str(definition.id)

    seed = admin_client.get(f"/api/research/conversations/{conversation['id']}/seed")
    assert seed.status_code == 200, seed.text
    assert seed.json() == {
        "tabs": [],
        "active_tab_id": None,
        "seed": {
            "workspace_kind": "workflow_automation",
            "workspace_id": str(definition.id),
        },
    }

    materialized = admin_client.post(
        f"/api/research/conversations/{conversation['id']}/tabs",
        json={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(definition.id),
            "set_active": True,
        },
    )
    assert materialized.status_code == 201, materialized.text
    body = materialized.json()
    assert len(body["tabs"]) == 1
    tab = body["tabs"][0]
    assert tab["workspace_kind"] == "workflow_automation"
    assert tab["workspace_id"] == str(definition.id)
    assert tab["is_active"] is True
    assert body["active_tab_id"] == tab["id"]

    post_seed = admin_client.get(f"/api/research/conversations/{conversation['id']}/seed")
    assert post_seed.status_code == 200, post_seed.text
    post_seed_body = post_seed.json()
    assert post_seed_body["seed"] is None
    assert post_seed_body["active_tab_id"] == tab["id"]
    assert post_seed_body["tabs"][0]["workspace_kind"] == "workflow_automation"


def test_workspace_seed_open_reuses_existing_conversation(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = _definition(db_session, project, admin_user)
    payload = {
        "workspace_kind": "workflow_automation",
        "workspace_id": str(definition.id),
        "mode": "build",
        "title": definition.name,
    }

    first = admin_client.post("/api/research/conversations/from-workspace", json=payload)
    second = admin_client.post("/api/research/conversations/from-workspace", json=payload)

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert second.json()["id"] == first.json()["id"]


def test_workspace_tab_open_rejects_cross_project_workspace(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation_definition = _definition(
        db_session, project, admin_user, name="Conversation project automation"
    )
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        description="cross-project probe",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    other_definition = _definition(
        db_session, other_project, admin_user, name="Other project automation"
    )
    opened = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(conversation_definition.id),
            "mode": "build",
        },
    )
    assert opened.status_code == 201, opened.text

    response = admin_client.post(
        f"/api/research/conversations/{opened.json()['id']}/tabs",
        json={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(other_definition.id),
            "set_active": True,
        },
    )

    assert response.status_code == 404


def test_workflow_automation_workspace_snapshots_use_registry_resolver(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = _definition(db_session, project, admin_user, name="Snapshot automation")

    created = admin_client.post(
        "/api/workspace-snapshots",
        json={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(definition.id),
            "state": {
                "workspace_id": str(definition.id),
                "selected_node_key": "shape_report",
            },
        },
    )
    assert created.status_code == 201, created.text

    listed = admin_client.get(
        "/api/workspace-snapshots",
        params={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(definition.id),
        },
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["state"]["selected_node_key"] == "shape_report"


def test_non_admin_cannot_open_workflow_automation_workspace(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    definition = _definition(db_session, project, admin_user)

    response = client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(definition.id),
            "mode": "build",
        },
        headers=auth_headers(normal_user),
    )

    assert response.status_code == 404


def test_unknown_workflow_automation_workspace_returns_404(
    admin_client: TestClient,
) -> None:
    response = admin_client.post(
        "/api/research/conversations/from-workspace",
        json={
            "workspace_kind": "workflow_automation",
            "workspace_id": str(uuid.uuid4()),
            "mode": "build",
        },
    )

    assert response.status_code == 404
