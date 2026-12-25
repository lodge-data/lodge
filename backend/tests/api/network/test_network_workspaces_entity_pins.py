from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.projects.projects import Project
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.tests.api.network.network_workspaces_test_helpers import (
    create_workspace,
    seed_entity,
)
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.integration


class TestNetworkWorkspaceEntityPins:
    """Lineage redesign: per-entity pins on a NetworkWorkspace.

    Pinning an entity to a workspace inserts a join row AND emits
    ENTITY -> NETWORK_WORKSPACE (edge_type 'placed_on') so lineage
    walks downstream from the entity surface every workspace
    where it's pinned. Unpinning removes both.
    """

    def test_pin_creates_join_row_and_lineage_edge(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace_id = create_workspace(admin_client, project)
        entity = seed_entity(db_session, project, "Alice")

        res = admin_client.post(
            f"/api/network/workspaces/{workspace_id}/entities",
            json={"entity_id": str(entity.id)},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["workspace_id"] == str(workspace_id)
        assert body["entity_id"] == str(entity.id)

        # Join row landed.
        pins = list(
            db_session.scalars(
                select(NetworkWorkspaceEntity).where(
                    NetworkWorkspaceEntity.workspace_id == workspace_id,
                )
            ).all()
        )
        assert len(pins) == 1

        # Lineage edge landed with the right shape.
        edges = list(
            db_session.scalars(
                select(AssetEdge).where(
                    AssetEdge.upstream_id == entity.id,
                    AssetEdge.downstream_id == workspace_id,
                )
            ).all()
        )
        assert len(edges) == 1
        edge = edges[0]
        assert edge.upstream_kind == "entity"
        assert edge.downstream_kind == "network_workspace"
        assert edge.edge_type == "placed_on"
        assert edge.created_by is not None  # admin_user
        assert edge.downstream_locator == {
            "entity_id": str(entity.id),
            "pin_id": str(pins[0].id),
        }
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["pin_id"] == str(pins[0].id)
        assert edge.edge_metadata["entity_id"] == str(entity.id)

    def test_pin_is_idempotent(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace_id = create_workspace(admin_client, project)
        entity = seed_entity(db_session, project, "Alice")

        first = admin_client.post(
            f"/api/network/workspaces/{workspace_id}/entities",
            json={"entity_id": str(entity.id)},
        )
        second = admin_client.post(
            f"/api/network/workspaces/{workspace_id}/entities",
            json={"entity_id": str(entity.id)},
        )
        assert first.status_code == 201
        assert second.status_code == 201
        assert first.json()["id"] == second.json()["id"]

        pins = list(
            db_session.scalars(
                select(NetworkWorkspaceEntity).where(
                    NetworkWorkspaceEntity.workspace_id == workspace_id,
                )
            ).all()
        )
        assert len(pins) == 1
        edges = list(
            db_session.scalars(
                select(AssetEdge).where(AssetEdge.downstream_id == workspace_id)
            ).all()
        )
        assert len(edges) == 1

    def test_pin_rejects_cross_project_entity(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace_id = create_workspace(admin_client, project)
        # Entity in a different project must be invisible from this
        # workspace's pin endpoint.
        other_project = Project(
            id=uuid.uuid4(),
            name="Other",
            description="",
            owner_id=project.owner_id,
            tenant_id=project.tenant_id,
        )
        db_session.add(other_project)
        db_session.commit()
        other_entity = seed_entity(db_session, other_project, "Outsider")

        res = admin_client.post(
            f"/api/network/workspaces/{workspace_id}/entities",
            json={"entity_id": str(other_entity.id)},
        )
        assert res.status_code == 404

    def test_list_returns_pinned_entities_in_order(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace_id = create_workspace(admin_client, project)
        alice = seed_entity(db_session, project, "Alice")
        bob = seed_entity(db_session, project, "Bob")
        admin_client.post(
            f"/api/network/workspaces/{workspace_id}/entities",
            json={"entity_id": str(alice.id)},
        )
        admin_client.post(
            f"/api/network/workspaces/{workspace_id}/entities",
            json={"entity_id": str(bob.id)},
        )

        listing = admin_client.get(f"/api/network/workspaces/{workspace_id}/entities")
        assert listing.status_code == 200
        entity_ids = [row["entity_id"] for row in listing.json()]
        assert entity_ids == [str(alice.id), str(bob.id)]

    def test_unpin_removes_join_and_lineage(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace_id = create_workspace(admin_client, project)
        entity = seed_entity(db_session, project, "Alice")
        admin_client.post(
            f"/api/network/workspaces/{workspace_id}/entities",
            json={"entity_id": str(entity.id)},
        )

        res = admin_client.delete(
            f"/api/network/workspaces/{workspace_id}/entities/{entity.id}",
        )
        assert res.status_code == 204
        db_session.expire_all()

        pins = list(
            db_session.scalars(
                select(NetworkWorkspaceEntity).where(
                    NetworkWorkspaceEntity.workspace_id == workspace_id,
                )
            ).all()
        )
        edges = list(
            db_session.scalars(
                select(AssetEdge).where(AssetEdge.downstream_id == workspace_id)
            ).all()
        )
        assert pins == []
        assert edges == []

    def test_unpin_nonexistent_is_204(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        """DELETE on a non-pin returns 204 not 404, same posture as
        other idempotent-detach endpoints in the codebase.
        """
        workspace_id = create_workspace(admin_client, project)
        ghost_entity_id = uuid.uuid4()
        res = admin_client.delete(
            f"/api/network/workspaces/{workspace_id}/entities/{ghost_entity_id}",
        )
        assert res.status_code == 204

    def test_a_pin_on_a_merged_away_entity_presents_and_unpins_as_its_survivor(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        workspace_id = create_workspace(admin_client, project)
        keeper = seed_entity(db_session, project, "Keeper")
        duplicate = seed_entity(db_session, project, "Duplicate")
        for entity in (duplicate, keeper):
            res = admin_client.post(
                f"/api/network/workspaces/{workspace_id}/entities",
                json={"entity_id": str(entity.id)},
            )
            assert res.status_code == 201, res.text
        with system_scope(db_session):
            merge_entity_batch(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                keeper_entity_id=keeper.id,
                duplicate_entity_ids=[duplicate.id],
                actor_id=None,
                canonical_name=None,
                note="same person",
            )
        db_session.commit()

        listed = admin_client.get(f"/api/network/workspaces/{workspace_id}/entities")
        assert listed.status_code == 200, listed.text
        assert [pin["entity_id"] for pin in listed.json()] == [str(keeper.id)]

        res = admin_client.delete(f"/api/network/workspaces/{workspace_id}/entities/{keeper.id}")
        assert res.status_code == 204
        db_session.expire_all()
        remaining = db_session.scalars(
            select(NetworkWorkspaceEntity).where(
                NetworkWorkspaceEntity.workspace_id == workspace_id,
            )
        ).all()
        assert remaining == []
        edges = db_session.scalars(
            select(AssetEdge).where(AssetEdge.downstream_id == workspace_id)
        ).all()
        assert edges == []
