"""Tests for the NetworkMapping draft CRUD + /facets + /graph API."""

from __future__ import annotations

import json
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformKind, TransformOperationKind
from backend.models.workspaces.network_mappings import NetworkMapping

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_node_table(session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "person_id": [1, 2, 3, 4],
            "name": ["Alice", "Bob", "Carol", "Dan"],
            "dept": ["eng", "eng", "ops", "ops"],
            "salary": [100, 120, 90, 110],
        }
    )
    return create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="nodes",
        df=df,
        source_filename="nodes.csv",
    )


def _seed_edge_table(session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "src": [1, 1, 2, 3],
            "dst": [2, 3, 3, 4],
            "w": [5, 2, 7, 1],
        }
    )
    return create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="edges",
        df=df,
        source_filename="edges.csv",
    )


def _valid_payload(
    project: Project, node_dt: DataTable, edge_dt: DataTable, **overrides: Any
) -> dict:
    payload = {
        "project_id": str(project.id),
        "display_name": "Team network",
        "node_table_id": str(node_dt.id),
        "edge_table_id": str(edge_dt.id),
        "node_id_col": "person_id",
        "node_label_col": "name",
        "edge_source_col": "src",
        "edge_target_col": "dst",
        "edge_weight_col": "w",
        "filters": [
            {"col": "dept", "type": "multi", "display_name": "Department"},
            {"col": "salary", "type": "range", "display_name": "Salary"},
        ],
    }
    payload.update(overrides)
    return payload


def _seed_transform_owned_mapping(
    session: Session,
    project: Project,
    node_dt: DataTable,
    edge_dt: DataTable,
) -> NetworkMapping:
    transform = Transform(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Build team graph",
        kind=TransformKind.SQL.value,
        operation_kind=TransformOperationKind.CODE.value,
        source_code="select 1",
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)

    mapping = NetworkMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_transform_id=transform.id,
        display_name="Transform graph",
        node_table_id=node_dt.id,
        edge_table_id=edge_dt.id,
        node_id_col="person_id",
        node_label_col="name",
        edge_source_col="src",
        edge_target_col="dst",
        edge_weight_col="w",
        filters=[],
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


# ---------------------------------------------------------------------------
# CRUD validation
# ---------------------------------------------------------------------------


class TestCreateNetworkMapping:
    def test_valid_payload_creates_mapping(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)

        resp = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["display_name"] == "Team network"
        assert body["node_id_col"] == "person_id"
        assert len(body["filters"]) == 2

    def test_column_not_on_table_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)

        resp = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt, node_id_col="does_not_exist"),
        )
        assert resp.status_code == 400
        assert "does_not_exist" in resp.json()["detail"]

    def test_filter_column_not_on_tables_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)

        resp = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(
                project,
                node_dt,
                edge_dt,
                filters=[{"col": "missing", "type": "multi", "display_name": "X"}],
            ),
        )
        assert resp.status_code == 400


class TestUpdateNetworkMapping:
    def test_patch_filters_with_unknown_column_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        create = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt),
        )
        mapping_id = create.json()["id"]

        resp = admin_client.patch(
            f"/api/network/mappings/{mapping_id}",
            json={"filters": [{"col": "nope", "type": "multi", "display_name": "X"}]},
        )
        assert resp.status_code == 400


class TestTransformOwnedNetworkMapping:
    def test_patch_transform_projection_is_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        mapping = _seed_transform_owned_mapping(db_session, project, node_dt, edge_dt)

        resp = admin_client.patch(
            f"/api/network/mappings/{mapping.id}",
            json={"display_name": "Manual edit"},
        )
        assert resp.status_code == 409
        assert "source transform" in resp.json()["detail"]
        db_session.refresh(mapping)
        assert mapping.display_name == "Transform graph"

    def test_delete_transform_projection_is_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        mapping = _seed_transform_owned_mapping(db_session, project, node_dt, edge_dt)

        resp = admin_client.delete(f"/api/network/mappings/{mapping.id}")
        assert resp.status_code == 409
        assert "source transform" in resp.json()["detail"]
        assert db_session.get(NetworkMapping, mapping.id) is not None


# ---------------------------------------------------------------------------
# Facets
# ---------------------------------------------------------------------------


class TestFacets:
    def test_returns_distinct_values_and_range(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        create = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt),
        )
        mapping_id = create.json()["id"]

        resp = admin_client.get(f"/api/network/mappings/{mapping_id}/facets")
        assert resp.status_code == 200, resp.text
        facets = resp.json()
        assert facets["dept"]["type"] == "multi"
        assert sorted(facets["dept"]["values"]) == ["eng", "ops"]
        assert facets["salary"]["type"] == "range"
        assert facets["salary"]["min"] == 90
        assert facets["salary"]["max"] == 120


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


class TestGraph:
    def test_no_filters_returns_full_graph(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        create = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt),
        )
        mapping_id = create.json()["id"]

        resp = admin_client.get(f"/api/network/mappings/{mapping_id}/graph")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["stats"]["node_count"] == 4
        assert body["stats"]["edge_count"] == 4
        labels = {n["label"] for n in body["nodes"]}
        assert labels == {"Alice", "Bob", "Carol", "Dan"}
        # Weight column present on edges.
        assert all("weight" in e for e in body["edges"])

    def test_filter_subsets_correctly(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        create = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt),
        )
        mapping_id = create.json()["id"]

        filters = json.dumps({"dept": ["eng"]})
        resp = admin_client.get(
            f"/api/network/mappings/{mapping_id}/graph",
            params={"filters": filters},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        # Only Alice (1) and Bob (2) should survive.
        assert body["stats"]["node_count"] == 2
        ids = {n["id"] for n in body["nodes"]}
        assert ids == {1, 2}
        # Only the Alice->Bob edge should remain after node filtering.
        assert body["stats"]["edge_count"] == 1
        assert body["edges"][0]["source"] == 1
        assert body["edges"][0]["target"] == 2

    def test_filter_column_not_in_catalog_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        create = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt),
        )
        mapping_id = create.json()["id"]

        filters = json.dumps({"name": ["Alice"]})  # name is not in the catalog
        resp = admin_client.get(
            f"/api/network/mappings/{mapping_id}/graph",
            params={"filters": filters},
        )
        assert resp.status_code == 400

    def test_sql_injection_filter_column_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        create = admin_client.post(
            "/api/network/mappings",
            json=_valid_payload(project, node_dt, edge_dt),
        )
        mapping_id = create.json()["id"]

        filters = json.dumps({"dept; DROP TABLE users": ["eng"]})
        resp = admin_client.get(
            f"/api/network/mappings/{mapping_id}/graph",
            params={"filters": filters},
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Cross-project access
# ---------------------------------------------------------------------------


class TestAccessControl:
    def test_user_cannot_read_other_project_mapping(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Seed a mapping in `project` (owned by admin_user via the fixture).
        # `user_client` authenticates as `normal_user`, who does not own it.
        node_dt = _seed_node_table(db_session, project)
        edge_dt = _seed_edge_table(db_session, project)
        mapping = NetworkMapping(
            project_id=project.id,
            display_name="admin-only",
            node_table_id=node_dt.id,
            edge_table_id=edge_dt.id,
            node_id_col="person_id",
            node_label_col="name",
            edge_source_col="src",
            edge_target_col="dst",
            edge_weight_col="w",
            filters=[],
        )
        db_session.add(mapping)
        db_session.commit()
        db_session.refresh(mapping)

        resp = user_client.get(f"/api/network/mappings/{mapping.id}")
        assert resp.status_code == 404
