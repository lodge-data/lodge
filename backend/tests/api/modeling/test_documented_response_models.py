"""Responses of small public routes that no other API test calls.

Every 2xx response from a route with a documented model is checked against it
by the test client (backend/tests/support/response_contracts.py). These calls
give that check real payloads for the drive pickers, the pipelines that use a
connection, the resolution queue stats, the caller's project list, and the
entity and relationship detail reads of an object a read policy hides.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.pipeline_actors import pipeline_actor_scope  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class _Request:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def execute(self) -> dict[str, Any]:
        return self._payload


class _Collection:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def list(self, **_kwargs: Any) -> _Request:
        return _Request(self._payload)


class _DriveService:
    """The two Drive API calls the picker routes make."""

    def files(self) -> _Collection:
        return _Collection({"files": [{"id": "folder-a", "name": "Reports"}, {"id": "folder-b"}]})

    def drives(self) -> _Collection:
        return _Collection({"drives": [{"id": "drive-a", "name": "Team"}], "nextPageToken": "n2"})


@pytest.fixture
def drive_service(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.connectors.providers.google_drive import GoogleDriveStorageProvider
    from backend.core.connectors.security import accounts

    monkeypatch.setattr(accounts, "require_connection_owner", lambda *_args, **_kw: None)
    monkeypatch.setattr(accounts, "load_connector_credentials", lambda *_args, **_kw: {})
    monkeypatch.setattr(GoogleDriveStorageProvider, "_get_service", lambda _self: _DriveService())


@pytest.mark.usefixtures("drive_service")
def test_drive_picker_pages(admin_client: TestClient, connector: ConnectorConfig) -> None:
    folders = admin_client.get(f"/api/connectors/{connector.id}/drive/folders")
    assert folders.status_code == 200, folders.text
    assert folders.json() == {
        "folders": [
            {"id": "folder-a", "name": "Reports"},
            {"id": "folder-b", "name": "folder-b"},
        ],
        "next_page_token": None,
    }

    drives = admin_client.get(f"/api/connectors/{connector.id}/drive/shared-drives")
    assert drives.status_code == 200, drives.text
    assert drives.json() == {
        "drives": [{"id": "drive-a", "name": "Team"}],
        "next_page_token": "n2",
    }


def _pipeline(session: Session, project: Project, admin_user: User, nodes: list[dict]) -> Any:
    from backend.models.pipelines import ManagedPipelineDefinitionCreate
    from backend.modules.managed_pipelines import create_pipeline_definition

    return create_pipeline_definition(
        session,
        project=project,
        actor_id=admin_user.id,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {"project_id": str(project.id), "name": f"Pipeline {uuid.uuid4()}", "nodes": nodes}
        ),
    )


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_connection_lists_the_pipelines_that_use_it_and_cannot_sync_itself(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    sync_step = {
        "node_key": "sync_drive",
        "node_type": "connector_sync",
        "config": {"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
    }
    using = _pipeline(db_session, project, admin_user, [sync_step])
    _pipeline(db_session, project, admin_user, [{**sync_step, "enabled": False}])
    db_session.commit()

    response = admin_client.get(f"/api/connectors/{connector.id}/pipelines")

    assert response.status_code == 200, response.text
    assert response.json() == [{"id": str(using.id), "name": using.name, "triggers_enabled": True}]
    assert admin_client.post(f"/api/connectors/{connector.id}/sync").status_code in {404, 405}


def test_connection_used_by_nothing_lists_no_pipelines(
    admin_client: TestClient, connector: ConnectorConfig
) -> None:
    response = admin_client.get(f"/api/connectors/{connector.id}/pipelines")

    assert response.status_code == 200, response.text
    assert response.json() == []


def test_resolution_decision_stats(admin_client: TestClient, project: Project) -> None:
    response = admin_client.get(
        f"/api/admin/entity-resolution-decisions/stats?project_id={project.id}"
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"by_status", "proposed_by_type", "active_runs_by_type"}
    assert body["by_status"]["proposed"] == 0


def test_list_my_projects(admin_client: TestClient, project: Project) -> None:
    response = admin_client.get("/api/auth/me/projects")

    assert response.status_code == 200, response.text
    assert {"id": str(project.id), "name": project.name} in response.json()


def test_restricted_entity_and_relationship_details_are_not_found(
    user_client: TestClient, db_session: Session, normal_user: User, project: Project
) -> None:
    hidden, visible = (
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="account",
            canonical_name=name,
            properties=properties,
            mention_count=1,
        )
        for name, properties in (
            ("Restricted Bank", {"region": "Midwest"}),
            ("Open Bank", {"region": "South"}),
        )
    )
    db_session.add_all([hidden, visible])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=visible.id,
        to_entity_id=hidden.id,
        relationship_type="banks_with",
        properties={"since": 2020},
    )
    db_session.add(relationship)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    hidden_id, relationship_id = hidden.id, relationship.id

    keys = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, keys, hidden_id, "staff")
    db_session.commit()

    # A restricted record has no redacted stub: it is absent, and so is an edge
    # that names it (its access tuple includes both endpoints').
    entity = user_client.get(f"/api/ontology/entities/{hidden_id}?project_id={project.id}")
    assert entity.status_code == 404, entity.text
    edge = user_client.get(f"/api/ontology/relationships/{relationship_id}")
    assert edge.status_code == 404, edge.text
    assert "banks_with" not in edge.text
    open_entity = user_client.get(f"/api/ontology/entities/{visible.id}?project_id={project.id}")
    assert open_entity.status_code == 200, open_entity.text
    assert "Restricted Bank" not in open_entity.text
