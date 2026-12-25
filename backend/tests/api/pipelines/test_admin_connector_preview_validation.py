"""Validation and predicted-output tests for admin connector preview."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.tests.api.pipelines.admin_connector_preview_test_helpers import (
    make_coingecko_connector,
    make_datatable,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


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
    other = make_coingecko_connector(
        db_session, project, coin_ids=["bitcoin"], display_name="other"
    )
    make_datatable(db_session, project, name="bitcoin", connector_id=other.id)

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
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "openalex",
            "config_json": {"search_query": "*"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["predicted_tables"] is None
