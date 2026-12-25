from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace
from backend.tests.api.network.network_workspaces_test_helpers import seed_mapping

pytestmark = pytest.mark.integration


class TestNetworkWorkspaceApi:
    def test_create_entities_source(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        response = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "Ontology view",
                "source_type": "entities",
            },
        )
        assert response.status_code == 201, response.text
        row = response.json()
        assert row["name"] == "Ontology view"
        assert row["source_type"] == "entities"
        assert row["mapping_id"] is None
        assert row["settings_json"] == {}

    def test_create_entities_source_emits_canonical_asset_created(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        response = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "Webhook-visible view",
                "source_type": "entities",
            },
        )
        assert response.status_code == 201, response.text
        workspace_id = uuid.UUID(response.json()["id"])

        event = db_session.exec(
            select(DomainEvent)
            .where(DomainEvent.verb == "asset.created")
            .where(DomainEvent.asset_kind == "network_workspace")
            .where(DomainEvent.asset_id == workspace_id)
        ).one()

        assert event.project_id == project.id
        assert event.asset_id == workspace_id
        assert event.payload["asset_kind"] == "network_workspace"
        assert event.payload["name"] == "Webhook-visible view"
        assert event.payload["source_type"] == "entities"

    def test_create_mapping_requires_mapping_id(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        response = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "No mapping",
                "source_type": "mapping",
            },
        )
        assert response.status_code == 422

    def test_create_entities_rejects_mapping_id(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        mapping = seed_mapping(db_session, project)
        response = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "Stray mapping id",
                "source_type": "entities",
                "mapping_id": str(mapping.id),
            },
        )
        assert response.status_code == 422

    def test_create_mapping_source(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        mapping = seed_mapping(db_session, project)
        response = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "Mapping view",
                "source_type": "mapping",
                "mapping_id": str(mapping.id),
                "settings_json": {"shape_mode": "entity_type"},
            },
        )
        assert response.status_code == 201, response.text
        row = response.json()
        assert row["source_type"] == "mapping"
        assert row["mapping_id"] == str(mapping.id)
        assert row["settings_json"] == {"shape_mode": "entity_type"}

    def test_list_returns_most_recent_first(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        for name in ("First", "Second", "Third"):
            res = admin_client.post(
                "/api/network/workspaces",
                json={
                    "project_id": str(project.id),
                    "name": name,
                    "source_type": "entities",
                },
            )
            assert res.status_code == 201

        listing = admin_client.get(f"/api/network/workspaces?project_id={project.id}")
        assert listing.status_code == 200
        names = [r["name"] for r in listing.json()]
        assert names[0] == "Third"
        assert set(names) == {"First", "Second", "Third"}

    def test_list_hides_archived_by_default(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ):
        active = NetworkWorkspace(
            project_id=project.id,
            name="Active network",
            source_type="entities",
        )
        archived = NetworkWorkspace(
            project_id=project.id,
            name="Archived network",
            source_type="entities",
        )
        archived.archived_at = datetime.now(timezone.utc)
        db_session.add(active)
        db_session.add(archived)
        db_session.commit()

        listing = admin_client.get(f"/api/network/workspaces?project_id={project.id}")

        assert listing.status_code == 200, listing.text
        names = {r["name"] for r in listing.json()}
        assert "Active network" in names
        assert "Archived network" not in names

    def test_list_can_include_archived(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ):
        archived = NetworkWorkspace(
            project_id=project.id,
            name="Archived network",
            source_type="entities",
        )
        archived.archived_at = datetime.now(timezone.utc)
        db_session.add(archived)
        db_session.commit()

        listing = admin_client.get(
            f"/api/network/workspaces?project_id={project.id}&include_archived=true"
        )

        assert listing.status_code == 200, listing.text
        rows = {r["name"]: r for r in listing.json()}
        assert "Archived network" in rows
        assert rows["Archived network"]["archived_at"] is not None

    def test_patch_updates_settings_and_name(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        create = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "Initial",
                "source_type": "entities",
            },
        )
        row = create.json()
        patch = admin_client.patch(
            f"/api/network/workspaces/{row['id']}",
            json={"name": "Renamed", "settings_json": {"color_mode": "community"}},
        )
        assert patch.status_code == 200, patch.text
        updated = patch.json()
        assert updated["name"] == "Renamed"
        assert updated["settings_json"] == {"color_mode": "community"}

    def test_delete_removes_row(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        create = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "To delete",
                "source_type": "entities",
            },
        )
        row_id = create.json()["id"]
        delete_res = admin_client.delete(f"/api/network/workspaces/{row_id}")
        assert delete_res.status_code == 204
        follow_up = admin_client.get(f"/api/network/workspaces/{row_id}")
        assert follow_up.status_code == 404
