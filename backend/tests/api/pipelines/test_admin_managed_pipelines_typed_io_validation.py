"""Validation tests for managed-pipeline typed-IO upstream bindings."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.api.pipelines.admin_managed_pipelines_typed_io_test_helpers import (
    connector_to_transform_payload,
    datatable,
    post_definition,
    transform_with_inputs,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_upstream_node_key_must_reference_existing_node(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    input_table = datatable(db_session, project, name="raw")
    transform = transform_with_inputs(db_session, project, admin_user, input_tables=[input_table])
    payload = connector_to_transform_payload(
        project,
        connector,
        transform,
        transform_config_extras={"upstream_node_key": "does_not_exist"},
    )

    response = post_definition(admin_client, payload)
    assert response.status_code == 422
    assert "does_not_exist" in response.json()["detail"]


def test_upstream_node_key_cannot_self_reference(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    input_table = datatable(db_session, project, name="raw")
    transform = transform_with_inputs(db_session, project, admin_user, input_tables=[input_table])
    payload = connector_to_transform_payload(
        project,
        connector,
        transform,
        transform_config_extras={"upstream_node_key": "publish"},
    )

    response = post_definition(admin_client, payload)
    assert response.status_code == 422
    assert "itself" in response.json()["detail"]


def test_upstream_node_key_rejected_when_upstream_is_terminal_kind(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """A QUALITY_CHECK can gate the graph but is not a typed producer."""
    from backend.models.tables.data_quality_rules import DataQualityRule

    input_table_for_rule = datatable(db_session, project, name="rule_target")
    rule = DataQualityRule(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        asset_kind="datatable",
        asset_id=input_table_for_rule.id,
        name=f"rule-{uuid.uuid4()}",
        rule_type="row_count_min",
        config={"min": 1},
        enabled=True,
    )
    db_session.add(rule)
    db_session.commit()

    input_table = datatable(db_session, project, name="raw")
    transform = transform_with_inputs(db_session, project, admin_user, input_tables=[input_table])
    payload = connector_to_transform_payload(
        project,
        connector,
        transform,
        transform_config_extras={"upstream_node_key": "check_quality"},
    )
    payload["nodes"].insert(
        1,
        {
            "node_key": "check_quality",
            "node_type": "quality_check",
            "display_name": "Check quality",
            "config": {"rule_id": str(rule.id)},
            "dependencies": [{"node_key": "sync_source"}],
        },
    )

    response = post_definition(admin_client, payload)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "quality_check" in detail
    assert "typed upstream" in detail


def test_upstream_node_key_accepts_dynamic_transform_binding(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Transform-level upstream_node_key defers concrete table binding to runtime."""
    produced = datatable(db_session, project, name="A_produced")
    unrelated = datatable(db_session, project, name="B_unrelated")

    upstream_transform = transform_with_inputs(
        db_session,
        project,
        admin_user,
        input_tables=[unrelated],
        output_table=produced,
    )
    downstream_transform = transform_with_inputs(
        db_session, project, admin_user, input_tables=[unrelated]
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Dynamic IO {uuid.uuid4()}",
        "status": "active",
        "nodes": [
            {
                "node_key": "upstream",
                "node_type": "transform_run",
                "display_name": "Upstream",
                "config": {"transform_id": str(upstream_transform.id)},
            },
            {
                "node_key": "downstream",
                "node_type": "transform_run",
                "display_name": "Downstream",
                "config": {
                    "transform_id": str(downstream_transform.id),
                    "upstream_node_key": "upstream",
                },
            },
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual",
                "config": {},
            }
        ],
    }

    response = post_definition(admin_client, payload)
    assert response.status_code == 201, response.text
    downstream = next(node for node in response.json()["nodes"] if node["node_key"] == "downstream")
    assert downstream["dependencies"][0]["node_key"] == "upstream"


def test_upstream_node_key_accepts_matched_transform_chain(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Upstream transform produces table T; downstream transform takes table T."""
    pivot = datatable(db_session, project, name="pivot")
    seed = datatable(db_session, project, name="seed")

    upstream_transform = transform_with_inputs(
        db_session,
        project,
        admin_user,
        input_tables=[seed],
        output_table=pivot,
    )
    downstream_transform = transform_with_inputs(
        db_session, project, admin_user, input_tables=[pivot]
    )

    payload = {
        "project_id": str(project.id),
        "name": f"Chained {uuid.uuid4()}",
        "status": "active",
        "nodes": [
            {
                "node_key": "upstream",
                "node_type": "transform_run",
                "display_name": "Upstream",
                "config": {"transform_id": str(upstream_transform.id)},
            },
            {
                "node_key": "downstream",
                "node_type": "transform_run",
                "display_name": "Downstream",
                "config": {
                    "transform_id": str(downstream_transform.id),
                    "upstream_node_key": "upstream",
                },
            },
        ],
        "triggers": [
            {
                "trigger_key": "manual",
                "trigger_type": "manual",
                "display_name": "Manual",
                "config": {},
            }
        ],
    }

    response = post_definition(admin_client, payload)
    assert response.status_code == 201, response.text
