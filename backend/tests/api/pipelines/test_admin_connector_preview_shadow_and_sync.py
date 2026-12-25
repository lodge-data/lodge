"""Shadow warning and quota projection tests for connector preview."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.pipelines.admin_connector_preview_test_helpers import make_coingecko_connector

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_preview_detects_identical_scope_shadow(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    existing = make_coingecko_connector(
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
    make_coingecko_connector(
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
    existing = make_coingecko_connector(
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


def test_preview_quota_estimate_scales_with_cadence(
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
    projection = response.json()["quota_projection"]
    assert projection["est_syncs_per_month"] == 720


def test_preview_quota_when_no_cadence_provided(admin_client: TestClient, project: Project) -> None:
    response = admin_client.post(
        "/api/admin/connectors/preview",
        json={
            "project_id": str(project.id),
            "connector_type": "coingecko",
            "config_json": {"coin_ids": ["bitcoin"]},
        },
    )
    assert response.status_code == 200, response.text
    projection = response.json()["quota_projection"]
    assert projection["est_syncs_per_month"] is None
