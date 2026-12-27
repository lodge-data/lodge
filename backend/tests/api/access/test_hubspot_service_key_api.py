"""HubSpot connections accept a Service Key / Private App token alongside OAuth."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_hubspot_connector_can_be_created_with_service_key_and_rejects_blank(
    admin_client: TestClient, project: Project
) -> None:
    blank = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "hubspot",
            "display_name": "HubSpot Blank",
            "config": {"objects": ["contacts"]},
            "credentials": {},
        },
    )
    assert blank.status_code == 400
    assert "service key" in blank.json()["detail"].lower()

    created = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "hubspot",
            "display_name": "Heartland HubSpot CRM",
            "config": {"objects": ["contacts", "companies", "deals", "owners"]},
            "credentials": {"access_token": "pat-na2-test-service-key"},
        },
    )
    assert created.status_code == 200, created.text
    connector = created.json()
    assert connector["connector_type"] == "hubspot"
    assert connector["status"] == "active"
    assert connector["account_id"] is not None

    status_res = admin_client.get(f"/api/connectors/{connector['id']}/credentials")
    assert status_res.status_code == 200, status_res.text
    payload = status_res.json()
    assert payload["sign_in"] == "fields"
    assert payload["saved"] == ["access_token"]
