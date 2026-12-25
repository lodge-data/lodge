from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_operational_map_stream_requires_authentication(
    client: TestClient,
    project: Project,
) -> None:
    response = client.get(
        f"/api/realtime/projects/{project.id}/operational-map/events",
        params={"after": "invalid"},
    )

    assert response.status_code == 401


def test_operational_map_stream_rejects_an_invalid_cursor(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = admin_client.get(
        f"/api/realtime/projects/{project.id}/operational-map/events",
        params={"after": "invalid"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "invalid operational-map cursor"
