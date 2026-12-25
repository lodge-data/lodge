"""Tests for the typed-IO upstream_node_key contract on managed pipelines.

Covers the v1 design documented in
``backend/modules/managed_pipelines/typed_io.py``:

* ``upstream_node_key`` is accepted only on the downstream consumer
  kinds that materialize pipeline assets (datatable_materialization,
  transform_run).
* The named upstream must exist, must not be the same node, must be one
  of the producer kinds (connector_sync, datatable_materialization,
  transform_run), and its declared output asset must match one of the
  downstream's declared input slots - except connector_sync, whose
  asset_id is implicit and only kind-checked.
* Validation auto-adds the dependency edge if absent.
* The graph payload surfaces ``declared_output``, ``declared_inputs``,
  and ``upstream_node_key`` per node so the editor can render them.
"""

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


# ---------- happy paths ----------


def test_upstream_link_to_connector_auto_adds_dependency(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """Connector fan-out: transform's input only needs to BE a datatable;
    the specific id doesn't have to match anything (the connector
    produces a set we can't enumerate at config time)."""
    input_table = datatable(db_session, project, name="raw_orders")
    transform = transform_with_inputs(db_session, project, admin_user, input_tables=[input_table])

    payload = connector_to_transform_payload(
        project,
        connector,
        transform,
        transform_config_extras={"upstream_node_key": "sync_source"},
    )
    # Deliberately do NOT pre-declare the dependency edge; the validator
    # should auto-add it because the typed handoff implies ordering.

    response = post_definition(admin_client, payload)
    assert response.status_code == 201, response.text

    body = response.json()
    transform_node = next(node for node in body["nodes"] if node["node_type"] == "transform_run")
    assert transform_node["config"]["upstream_node_key"] == "sync_source"
    assert transform_node["dependencies"] == [
        {
            "node_key": "sync_source",
            "required": True,
            "on_failure": "stop_downstream",
            "include_upstream": False,
        }
    ]


def test_upstream_link_preserves_existing_dependency_metadata(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """When the dependency edge is already present with custom on_failure
    or include_upstream, the auto-add helper should not overwrite it."""
    input_table = datatable(db_session, project, name="raw")
    transform = transform_with_inputs(db_session, project, admin_user, input_tables=[input_table])
    payload = connector_to_transform_payload(
        project,
        connector,
        transform,
        transform_config_extras={"upstream_node_key": "sync_source"},
    )
    payload["nodes"][1]["dependencies"] = [
        {
            "node_key": "sync_source",
            "required": False,
            "on_failure": "continue",
            "include_upstream": True,
        }
    ]

    response = post_definition(admin_client, payload)
    assert response.status_code == 201, response.text
    transform_node = next(
        node for node in response.json()["nodes"] if node["node_type"] == "transform_run"
    )
    assert transform_node["dependencies"] == [
        {
            "node_key": "sync_source",
            "required": False,
            "on_failure": "continue",
            "include_upstream": True,
        }
    ]


def test_upstream_link_between_two_datatable_steps_requires_matching_id(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    """Two DATATABLE_MATERIALIZATION nodes wired together must share
    their bound datatable_id - the upstream produces that table, and
    the downstream refreshes the same table."""
    shared = datatable(db_session, project, name="shared")
    payload = {
        "project_id": str(project.id),
        "name": f"Datatable wiring {uuid.uuid4()}",
        "status": "active",
        "nodes": [
            {
                "node_key": "first",
                "node_type": "datatable_materialization",
                "display_name": "First",
                "config": {"datatable_id": str(shared.id)},
            },
            {
                "node_key": "second",
                "node_type": "datatable_materialization",
                "display_name": "Second",
                "config": {
                    "datatable_id": str(shared.id),
                    "upstream_node_key": "first",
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
