"""Pipeline, freshness, and mapping projection tests for connector preview."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.pipelines import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.tests.api.pipelines.admin_connector_preview_test_helpers import (
    make_coingecko_connector,
    make_datatable,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis", "acting_admin")]


def test_preview_lists_triggered_pipelines_for_existing_connector(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = make_coingecko_connector(
        db_session, project, coin_ids=["bitcoin"], display_name="cg"
    )
    body = ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=f"after sync {uuid.uuid4().hex[:8]}",
        status="active",
        freshness_policy={"warn_after_minutes": 30, "fail_after_minutes": 120},
        nodes=[
            ManagedPipelineNodeSpec(
                node_key="sync_market",
                node_type="connector_sync",
                display_name="Sync",
                config={"connector_id": str(connector.id)},
            )
        ],
        triggers=[
            ManagedPipelineTriggerSpec(
                trigger_key="manual",
                trigger_type="manual",
                display_name="Manual",
                config={},
            ),
            ManagedPipelineTriggerSpec(
                trigger_key="after_sync",
                trigger_type="connector_completion",
                display_name="After sync",
                config={"connector_id": str(connector.id)},
            ),
        ],
    )
    definition = create_pipeline_definition(
        db_session, project=project, body=body, actor_id=admin_user.id
    )

    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin"]},
            "connector_id": str(connector.id),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["triggered_pipelines"]) == 1
    triggered = body["triggered_pipelines"][0]
    assert triggered["definition_id"] == str(definition.id)
    assert triggered["freshness_policy"]["warn_after_minutes"] == 30


def test_preview_no_triggered_pipelines_for_new_connector(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin"]},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["triggered_pipelines"] == []


def test_preview_freshness_mismatch_warning_when_cadence_too_long(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = make_coingecko_connector(
        db_session, project, coin_ids=["bitcoin"], display_name="cg-mismatch"
    )
    spec = ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=f"strict {uuid.uuid4().hex[:8]}",
        status="active",
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 240},
        nodes=[
            ManagedPipelineNodeSpec(
                node_key="sync_market",
                node_type="connector_sync",
                display_name="Sync",
                config={"connector_id": str(connector.id)},
            )
        ],
        triggers=[
            ManagedPipelineTriggerSpec(
                trigger_key="manual",
                trigger_type="manual",
                display_name="Manual",
                config={},
            ),
            ManagedPipelineTriggerSpec(
                trigger_key="after_sync",
                trigger_type="connector_completion",
                display_name="After sync",
                config={"connector_id": str(connector.id)},
            ),
        ],
    )
    create_pipeline_definition(db_session, project=project, body=spec, actor_id=admin_user.id)

    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin"]},
            "connector_id": str(connector.id),
            "sync_interval_minutes": 1440,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    fp = body["freshness_projection"]
    assert fp["sync_cadence_minutes"] == 1440
    assert fp["downstream_warn_minutes"] == 60
    assert fp["mismatch_warning"] is not None
    assert "longer than" in fp["mismatch_warning"]


def test_preview_triggered_mappings_match_predicted_tables(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    table = make_datatable(db_session, project, name="bitcoin")
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name="bitcoin mapping",
        schema_fingerprint="fp",
        proposal_id=None,
        version=1,
        status="active",
        mapping_config={"entity_type": "Coin"},
    )
    db_session.add(mapping)
    db_session.commit()

    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin"]},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["triggered_mappings"]) == 1
    assert body["triggered_mappings"][0]["mapping_id"] == str(mapping.id)
    assert body["triggered_mappings"][0]["entity_type"] == "Coin"
