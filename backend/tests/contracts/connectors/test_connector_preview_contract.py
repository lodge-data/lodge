"""Integration tests for POST /admin/connectors/preview."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.managed_pipelines import create_pipeline_definition

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _make_coingecko_connector(
    session: Session, project: Project, *, coin_ids: list[str], display_name: str
) -> ConnectorConfig:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coingecko",
        display_name=display_name,
        credentials_encrypted=encrypt_credentials({}),
        status="active",
        config_json={"coin_ids": coin_ids},
    )
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return connector


def _create_definition(
    session: Session, project: Project, body: ManagedPipelineDefinitionCreate, actor: User
) -> ManagedPipelineDefinition:
    """Definitions are created by an accountable person, as through the API."""
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor.id))):
        return create_pipeline_definition(session, project=project, body=body, actor_id=actor.id)


def _make_datatable(
    session: Session, project: Project, *, name: str, connector_id: uuid.UUID | None = None
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
        connector_config_id=connector_id,
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def test_preview_returns_validation_error_for_invalid_coingecko_config(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": []},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["validation"]["ok"] is False
    assert "coin_ids" in body["validation"]["errors"][0]["message"]


def test_preview_returns_ok_validation_for_good_config(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin", "ethereum"]},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["validation"]["ok"] is True


def test_preview_rejects_unknown_connector_type(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "not_a_real_source",
            "config_json": {},
        },
    )
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# predicted_tables
# ---------------------------------------------------------------------------


def test_preview_predicts_coingecko_table_names(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["BITCOIN", "Ethereum"]},
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["output_kinds"] == ["tables"]
    names = [p["name"] for p in body["predicted_tables"]]
    assert names == ["bitcoin", "ethereum"]
    assert all(p["exists"] is False for p in body["predicted_tables"])


def test_preview_marks_arxiv_as_document_output(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "arxiv",
            "config_json": {
                "query": "large language models",
                "category": "cs.CL",
                "max_results": 5,
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["validation"]["ok"] is True
    assert body["output_kinds"] == ["documents"]
    assert body["predicted_tables"] == []


def test_preview_marks_courtlistener_recap_as_document_output(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "courtlistener_recap",
            "config_json": {
                "resource": "recap_documents",
                "docket_id": 69510553,
                "max_records_per_sync": 5,
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["validation"]["ok"] is True
    assert "api_token" in body["validation"]["warnings"][0]["message"]
    assert body["output_kinds"] == ["documents"]
    assert body["predicted_tables"] == []


def test_preview_validates_existing_courtlistener_recap_credentials(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project.id,
        connector_type="courtlistener_recap",
        display_name="RECAP",
        credentials_encrypted=encrypt_credentials({"api_token": "test-token"}),
        status="active",
        config_json={"resource": "recap_documents"},
    )
    db_session.add(connector)
    db_session.commit()

    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_id": str(connector.id),
            "connector_type": "courtlistener_recap",
            "config_json": {
                "resource": "docket_entries",
                "docket_id": 69510553,
                "max_records_per_sync": 5,
            },
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["validation"] == {"ok": True, "errors": [], "warnings": []}


def test_preview_flags_predicted_table_collision(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = _make_coingecko_connector(
        db_session, project, coin_ids=["bitcoin"], display_name="other"
    )
    _make_datatable(db_session, project, name="bitcoin", connector_id=other.id)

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
    bitcoin = next(p for p in body["predicted_tables"] if p["name"] == "bitcoin")
    assert bitcoin["exists"] is True
    assert bitcoin["would_collide_with_connector_id"] == str(other.id)


def test_preview_omits_predictions_for_sources_without_predictor(
    admin_client: TestClient, project: Project
) -> None:
    """openalex source has no predict_table_names override."""
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "openalex",
            "config_json": {"search_query": "*"},
        },
    )
    # openalex's __init__ may reject the empty query -- that's a
    # validation error, not a 500. The predicted_tables key is None
    # regardless because OpenAlex returns None from predict_table_names.
    assert response.status_code == 200, response.text
    assert response.json()["predicted_tables"] is None


# ---------------------------------------------------------------------------
# triggered_pipelines
# ---------------------------------------------------------------------------


def test_preview_lists_triggered_pipelines_for_existing_connector(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _make_coingecko_connector(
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
    definition = _create_definition(db_session, project, body, admin_user)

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


# ---------------------------------------------------------------------------
# freshness_projection
# ---------------------------------------------------------------------------


def test_preview_freshness_mismatch_warning_when_cadence_too_long(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    connector = _make_coingecko_connector(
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
    _create_definition(db_session, project, spec, admin_user)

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


# ---------------------------------------------------------------------------
# shadow_warning
# ---------------------------------------------------------------------------


def test_preview_detects_identical_scope_shadow(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    existing = _make_coingecko_connector(
        db_session, project, coin_ids=["bitcoin"], display_name="cg-original"
    )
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
    sw = body["shadow_warning"]
    assert sw is not None
    assert sw["existing_connector_id"] == str(existing.id)
    assert sw["overlap"] == "identical"


def test_preview_detects_partial_scope_overlap(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _make_coingecko_connector(
        db_session, project, coin_ids=["bitcoin", "ethereum"], display_name="cg-existing"
    )
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["ethereum", "solana"]},
        },
    )
    assert response.status_code == 200, response.text
    sw = response.json()["shadow_warning"]
    assert sw is not None
    assert sw["overlap"] == "partial"


def test_preview_excludes_self_from_shadow_when_editing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    existing = _make_coingecko_connector(
        db_session, project, coin_ids=["bitcoin"], display_name="cg-self"
    )
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin"]},
            "connector_id": str(existing.id),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["shadow_warning"] is None


# ---------------------------------------------------------------------------
# triggered_mappings
# ---------------------------------------------------------------------------


def test_preview_triggered_mappings_match_predicted_tables(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    table = _make_datatable(db_session, project, name="bitcoin")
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


# ---------------------------------------------------------------------------
# sync_projection
# ---------------------------------------------------------------------------


def test_preview_sync_estimate_scales_with_cadence(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin"]},
            "sync_interval_minutes": 60,
        },
    )
    assert response.status_code == 200, response.text
    projection = response.json()["sync_projection"]
    assert projection["est_syncs_per_month"] == 720  # 30*24*60 / 60


def test_preview_sync_estimate_when_no_cadence_provided(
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
    projection = response.json()["sync_projection"]
    assert projection["est_syncs_per_month"] is None
