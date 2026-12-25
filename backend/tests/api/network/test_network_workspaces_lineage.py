from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.tests.api.network.network_workspaces_test_helpers import seed_mapping

pytestmark = pytest.mark.integration


class TestNetworkWorkspaceLineage:
    """Lineage redesign: creating a mapping-bound workspace
    must emit a NETWORK_MAPPING -> NETWORK_WORKSPACE edge so the
    workspace shows up downstream of the mapping in lineage queries.

    Per-entity edges are deferred; Lodge's source_type=entities
    workspace is an implicit view over the project's whole entity
    set, not a per-entity placement, so a meaningful per-entity
    edge would require a placement model that doesn't exist yet.
    """

    def test_mapping_workspace_creates_lineage_edge(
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
                "name": "Lineage check",
                "source_type": "mapping",
                "mapping_id": str(mapping.id),
            },
        )
        assert response.status_code == 201, response.text
        workspace_id = uuid.UUID(response.json()["id"])

        edges = list(
            db_session.scalars(
                select(AssetEdge).where(
                    col(AssetEdge.upstream_id) == mapping.id,
                    col(AssetEdge.downstream_id) == workspace_id,
                )
            ).all()
        )
        assert len(edges) == 1
        edge = edges[0]
        assert edge.upstream_kind == "network_mapping"
        assert edge.downstream_kind == "network_workspace"
        assert edge.edge_type == "derived_from"
        assert edge.emitter_kind == "system"
        assert edge.created_by is not None
        assert edge.tenant_id == project.tenant_id
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["source_type"] == "mapping"

        lineage = admin_client.get(
            f"/api/assets/{AssetKind.NETWORK_WORKSPACE.value}/{workspace_id}/lineage",
            params={"direction": "upstream", "depth": 1},
        )
        assert lineage.status_code == 200, lineage.text
        body = lineage.json()
        assert {(node["kind"], node["id"]) for node in body["nodes"]} == {
            (AssetKind.NETWORK_WORKSPACE.value, str(workspace_id)),
            (AssetKind.NETWORK_MAPPING.value, str(mapping.id)),
        }
        assert [
            (edge["upstream_kind"], edge["upstream_id"], edge["downstream_kind"])
            for edge in body["edges"]
        ] == [
            (
                AssetKind.NETWORK_MAPPING.value,
                str(mapping.id),
                AssetKind.NETWORK_WORKSPACE.value,
            )
        ]

    def test_entities_workspace_does_not_create_lineage_edge(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        response = admin_client.post(
            "/api/network/workspaces",
            json={
                "project_id": str(project.id),
                "name": "Entities view",
                "source_type": "entities",
            },
        )
        assert response.status_code == 201, response.text
        workspace_id = uuid.UUID(response.json()["id"])

        edges = list(
            db_session.scalars(
                select(AssetEdge).where(col(AssetEdge.downstream_id) == workspace_id)
            ).all()
        )
        # source_type=entities is an implicit view over project entities;
        # no specific upstream to point at, so no edge is emitted.
        assert edges == []
