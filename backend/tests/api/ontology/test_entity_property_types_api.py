"""Declared property types, and refusal of undeclared ones, on the REST and MCP write paths."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.api.access.oauth_mcp_support import no_admission_maintenance  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PROPERTIES = [
    {"name": "age", "type": "number", "integer": True, "temporal": False},
    {"name": "active", "type": "boolean", "temporal": False},
    {"name": "born", "type": "date", "temporal": False},
    {"name": "homepage", "type": "url", "temporal": False},
    {"name": "status", "type": "enum", "enum_values": ["prospect", "client"], "temporal": False},
    {"name": "footprint", "type": "geometry"},
]


def _create_type(client: TestClient, project: Project) -> dict:
    response = client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "contact",
            "display_name": "Contact",
            "properties": PROPERTIES,
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _create(client: TestClient, project: Project, properties: dict):
    return client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": "contact",
            "canonical_name": f"Contact {uuid.uuid4().hex[:6]}",
            "properties": properties,
        },
    )


def test_create_normalizes_unambiguous_values(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created_type = _create_type(admin_client, project)
    assert "strict_properties" not in created_type
    assert created_type["properties"][0]["integer"] is True
    response = _create(
        admin_client,
        project,
        {
            "age": "41",
            "active": "true",
            "born": "1983-07-04T00:00:00Z",
            "homepage": "https://example.com",
            "status": "client",
            "footprint": {"type": "Point", "coordinates": [-89.4, 43.07]},
        },
    )
    assert response.status_code == 201, response.text
    entity = db_session.get(Entity, uuid.UUID(response.json()["id"]))
    assert entity is not None
    assert entity.properties == {
        "age": 41,
        "active": True,
        "born": "1983-07-04T00:00:00+00:00",
        "homepage": "https://example.com",
        "status": "client",
        "footprint": "POINT (-89.4 43.07)",
    }
    assert response.json()["hints"] == []


@pytest.mark.parametrize(
    ("prop", "value", "needle"),
    [
        ("age", "forty", "declared 'number' (whole numbers only)"),
        ("age", 41.5, "whole number"),
        ("active", "yes", "declared 'boolean'"),
        ("born", "07/04/1983", "declared 'date'"),
        ("homepage", "example.com", "declared 'url'"),
        ("status", "lead", 'one of "prospect", "client"'),
        ("footprint", "POLYGON ((0 0", "declared 'geometry'"),
    ],
)
def test_create_refuses_invalid_values_with_an_example(
    admin_client: TestClient, project: Project, prop: str, value: object, needle: str
) -> None:
    _create_type(admin_client, project)
    response = _create(admin_client, project, {prop: value})
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert f"'{prop}'" in detail and "'contact'" in detail and needle in detail
    assert "Send a value such as" in detail


def test_profile_edit_checks_types_and_refuses_undeclared(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _create_type(admin_client, project)
    entity_id = _create(admin_client, project, {}).json()["id"]
    url = f"/api/ontology/entities/{entity_id}/profile"
    refused = admin_client.patch(url, json={"properties": {"active": "maybe"}})
    assert refused.status_code == 422 and "'active'" in refused.json()["detail"]
    undeclared = admin_client.patch(url, json={"properties": {"age": "7", "nickname": "Ace"}})
    assert undeclared.status_code == 422, undeclared.text
    assert "'nickname' is not declared on entity type 'contact'" in undeclared.json()["detail"]
    edited = admin_client.patch(url, json={"properties": {"age": "7"}})
    assert edited.status_code == 200, edited.text
    assert edited.json()["properties"]["age"] == 7
    assert edited.json()["hints"] == []


def test_undeclared_properties_are_refused_on_every_write_path(
    admin_client: TestClient, project: Project
) -> None:
    _create_type(admin_client, project)
    refused = _create(admin_client, project, {"nickname": "Ace"})
    assert refused.status_code == 422
    assert "update_entity_type" in refused.json()["detail"]
    entity_id = _create(admin_client, project, {"age": 3}).json()["id"]
    bulk = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={
            "items": [{"entity_id": entity_id, "properties": {"nickname": "Ace"}}],
        },
    )
    assert bulk.status_code == 200
    assert (bulk.json()["results"][0]["ok"], bulk.json()["results"][0]["status"]) == (False, 422)


@pytest.mark.usefixtures("no_admission_maintenance")
def test_mcp_tool_call_gets_the_type_refusal(client: TestClient, db_session: Session) -> None:
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
    from backend.tests.api.access.oauth_mcp_support import issue_key, make_project, make_user

    person = make_user(db_session)
    project = make_project(db_session, person)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="contact",
            display_name="Contact",
            properties=PROPERTIES,
        )
    )
    db_session.commit()
    key = issue_key(db_session, person, ["read:entities", "write:entities"], [project.id])
    response = client.post(
        "/api/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "create_entity",
                "arguments": {
                    "body": {
                        "project_id": str(project.id),
                        "entity_type": "contact",
                        "canonical_name": "Ada",
                        "properties": {"status": "lead"},
                    }
                },
            },
        },
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    text = result["content"][0]["text"]
    assert result["isError"] is True and text.startswith("HTTP 422"), text
    assert "'status'" in text and "declared 'enum'" in text
