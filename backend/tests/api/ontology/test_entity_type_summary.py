"""Counts-only facets preserve scope and never read property metadata."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import entity_facets
from backend.models.projects.projects import Project
from backend.tests.api.modeling.test_public_app_serving import _entity
from backend.tests.api.network.test_public_app_network_reads import _token


def _no_property_read(*args, **kwargs):
    raise AssertionError("A counts-only request must not read properties")


@pytest.mark.parametrize("stats", [False, True])
def test_counts_only_skips_both_property_read_paths(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    stats: bool,
) -> None:
    _entity(db_session, project, "Counted object")
    params = {
        "project_id": str(project.id),
        "include_all": "true",
        "include_property_stats": "false",
    }
    original = admin_client.get("/api/ontology/entities/facets", params=params)
    assert original.status_code == 200, original.text
    assert original.json()["entity_types"][0]["count"] == 1
    assert original.json()["entity_types"][0]["latest_at"] is not None
    monkeypatch.setattr(entity_facets, "project_property_facets", _no_property_read)
    monkeypatch.setattr(entity_facets, "project_property_facet_schema", _no_property_read)
    response = admin_client.get(
        "/api/ontology/entities/facets",
        params={
            **params,
            "include_properties": "false",
            "include_property_stats": str(stats).lower(),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["entity_types"] == original.json()["entity_types"]
    assert response.json()["filterable_properties"] == []
    assert response.json()["filter_format"] == ""


def test_public_type_summary_keeps_publication_scope(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _entity(db_session, project, "Public object")
    token = _token(publisher, project)
    url = f"/api/public-apps/{token}/ontology/entities/facets"
    original = visitor.get(url, params={"include_all": "true", "include_property_stats": "false"})
    assert original.status_code == 200, original.text
    monkeypatch.setattr(entity_facets, "project_property_facets", _no_property_read)
    monkeypatch.setattr(entity_facets, "project_property_facet_schema", _no_property_read)
    counts_only = {"include_all": "true", "include_properties": "false"}
    # A visitor cannot point the read at a project the publication does not name.
    other = visitor.get(url, params={**counts_only, "project_id": str(uuid.uuid4())})
    assert other.status_code == 404 and other.json() == {"detail": "Not found"}
    response = visitor.get(url, params=counts_only)
    assert response.status_code == 200, response.text
    assert response.json()["entity_types"] == original.json()["entity_types"]
    assert response.json()["entity_types"][0]["count"] == 1
    assert response.json()["filterable_properties"] == []
    assert response.json()["filter_format"] == ""


def test_type_summary_still_checks_project_access(admin_client: TestClient) -> None:
    response = admin_client.get(
        "/api/ontology/entities/facets",
        params={
            "project_id": str(uuid.uuid4()),
            "include_properties": "false",
        },
    )
    assert response.status_code == 404
