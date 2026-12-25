"""Graph payload tests for managed-pipeline typed-IO metadata."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.api.pipelines.admin_managed_pipelines_typed_io_test_helpers import (
    columns,
    connector_to_transform_payload,
    datatable,
    post_definition,
    transform_with_inputs,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_graph_payload_surfaces_declared_output_and_inputs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """Graph endpoint surfaces declared_output, declared_inputs, and upstream key."""
    input_table = datatable(
        db_session,
        project,
        name="orders_raw",
        table_columns=columns("id", "amount", "currency"),
    )
    output_table = datatable(
        db_session,
        project,
        name="orders_clean",
        table_columns=columns("id", "amount_usd"),
    )
    transform = transform_with_inputs(
        db_session,
        project,
        admin_user,
        input_tables=[input_table],
        output_table=output_table,
    )

    payload = connector_to_transform_payload(
        project,
        connector,
        transform,
        transform_config_extras={"upstream_node_key": "sync_source"},
    )
    response = post_definition(admin_client, payload)
    assert response.status_code == 201, response.text
    definition_id = response.json()["id"]

    graph = admin_client.get(f"/api/admin/pipelines/definitions/{definition_id}/graph")
    assert graph.status_code == 200, graph.text
    nodes = {row["node_key"]: row for row in graph.json()["nodes"]}

    connector_node = nodes["sync_source"]
    assert connector_node["declared_output"]["asset_kind"] == "primitive_asset_bundle"
    # Connector fan-out: kind known, exact id not.
    assert connector_node["declared_output"]["asset_id"] is None
    assert connector_node["upstream_node_key"] is None
    assert (
        connector_node["declared_output"]["display_name"]
        == f"Primitive assets synced by {connector.display_name}"
    )

    transform_node = nodes["publish"]
    assert transform_node["upstream_node_key"] == "sync_source"
    assert transform_node["declared_output"]["asset_kind"] == "datatable"
    assert transform_node["declared_output"]["asset_id"] == str(output_table.id)
    assert transform_node["declared_output"]["display_name"] == "orders_clean"
    assert transform_node["declared_output"]["column_count"] == 2
    assert len(transform_node["declared_inputs"]) == 1
    declared_input = transform_node["declared_inputs"][0]
    assert declared_input["asset_kind"] == "datatable"
    assert declared_input["asset_id"] is None
    assert declared_input["role"] == "orders_raw"


def test_graph_payload_uses_connector_type_when_display_name_blank(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Blank connector display_name falls back to connector_type in graph labels."""
    from backend.core.connectors.security.crypto import encrypt_credentials

    bare_connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake"}),
        status="active",
        config_json={},
    )
    db_session.add(bare_connector)
    db_session.commit()

    output_table = datatable(db_session, project, name="out")
    transform = transform_with_inputs(
        db_session,
        project,
        admin_user,
        input_tables=[datatable(db_session, project, name="in")],
        output_table=output_table,
    )
    payload = connector_to_transform_payload(project, bare_connector, transform)
    response = post_definition(admin_client, payload)
    assert response.status_code == 201, response.text
    definition_id = response.json()["id"]

    graph = admin_client.get(f"/api/admin/pipelines/definitions/{definition_id}/graph")
    nodes = {row["node_key"]: row for row in graph.json()["nodes"]}
    assert (
        nodes["sync_source"]["declared_output"]["display_name"]
        == "Primitive assets synced by google_drive"
    )
