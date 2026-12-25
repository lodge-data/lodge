"""Governed qualifier configuration reaches the real relationship write boundary."""

import json

from sqlmodel import select

from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from tests.api.network.test_ontology_manual_graph_writes import _seed_types


def test_create_read_and_clear_relationship_identity_configuration(admin_client, project):
    body = {
        "project_id": str(project.id),
        "name": "reported_at",
        "display_name": "Reported at",
        "from_entity_type": "*",
        "to_entity_type": "*",
        "cardinality": "many_to_many",
        "properties": [{"name": "reporting_year", "type": "number"}],
        "qualifier_discriminators": ["reporting_year"],
    }
    for invalid in (["unknown"], ["reporting_year", "reporting_year"]):
        rejected = admin_client.post(
            "/api/admin/relationship-types", json={**body, "qualifier_discriminators": invalid}
        )
        assert rejected.status_code == 422, rejected.text
    created = admin_client.post("/api/admin/relationship-types", json=body)
    assert created.status_code == 201, created.text
    path = f"/api/admin/relationship-types/{created.json()['id']}?project_id={project.id}"
    read = admin_client.get(path)
    assert read.status_code == 200, read.text
    assert read.json()["qualifier_discriminators"] == ["reporting_year"]
    cleared = admin_client.patch(path, json={"properties": [], "qualifier_discriminators": []})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["qualifier_discriminators"] == []
    assert cleared.json()["properties"] == []


def test_manual_relationship_preserves_qualified_undated_episodes(
    admin_client, db_session, project
):
    _seed_types(db_session, project)
    definition = db_session.scalars(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.project_id == project.id
        )
    ).one()
    type_path = f"/api/admin/relationship-types/{definition.id}?project_id={project.id}"
    for invalid in (["unknown"], ["reporting_year", "reporting_year"]):
        response = admin_client.patch(type_path, json={"qualifier_discriminators": invalid})
        assert response.status_code == 422, response.text
    configured = admin_client.patch(
        type_path,
        json={
            "properties": [{"name": "reporting_year", "type": "number"}],
            "qualifier_discriminators": ["reporting_year"],
        },
    )
    assert configured.status_code == 200, configured.text
    assert configured.json()["qualifier_discriminators"] == ["reporting_year"]
    removed = admin_client.patch(type_path, json={"properties": []})
    assert removed.status_code == 422, removed.text
    endpoints = []
    for kind in ("church", "priest"):
        response = admin_client.post(
            "/api/ontology/entities",
            json={
                "project_id": str(project.id),
                "entity_type": kind,
                "canonical_name": kind,
            },
        )
        assert response.status_code == 201, response.text
        endpoints.append(response.json()["id"])

    def write(year):
        response = admin_client.post(
            "/api/ontology/relationships",
            json={
                "project_id": str(project.id),
                "from_entity_id": endpoints[0],
                "to_entity_id": endpoints[1],
                "relationship_type": "served_by",
                "properties": {"reporting_year": year},
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    first, second, replay = write(2024), write(2025), write(2024)
    assert first["id"] != second["id"]
    assert first["id"] == replay["id"]
    assert first["properties"]["reporting_year"] == 2024
    assert second["properties"]["reporting_year"] == 2025
    assert all(
        row.get("valid_from") is None and row.get("valid_to") is None for row in (first, second)
    )
    for invalid in (float("nan"), float("inf"), float("-inf")):
        response = admin_client.post(
            "/api/ontology/relationships",
            content=json.dumps(
                {
                    "project_id": str(project.id),
                    "from_entity_id": endpoints[0],
                    "to_entity_id": endpoints[1],
                    "relationship_type": "served_by",
                    "properties": {"reporting_year": invalid},
                }
            ),
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 422, response.text
        assert "finite JSON" in response.json()["detail"]
