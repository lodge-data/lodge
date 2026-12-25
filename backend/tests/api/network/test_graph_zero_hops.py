"""A graph read can name records and ask for no neighbours."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.models.projects.projects import Project


@pytest.mark.parametrize(
    ("path", "space"),
    [("/api/network/graph/binary", "lnglat"), ("/api/network/graph", "projection")],
)
def test_zero_hops_is_accepted(
    admin_client: TestClient, project: Project, path: str, space: str
) -> None:
    params = {
        "project_id": str(project.id),
        "space": space,
        "center_entity_id": str(uuid.uuid4()),
        "hops": 0,
        "min_x": -180,
        "min_y": -90,
        "max_x": 180,
        "max_y": 90,
    }
    accepted = admin_client.get(path, params=params)
    refused = admin_client.get(path, params={**params, "hops": -1})
    assert accepted.status_code < 400, accepted.text
    assert refused.status_code == 422
