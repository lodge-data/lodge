"""Temporal properties on the entity write path: refusal, dated writes, hints.

Properties declared temporal reject undated values, accept dated observations,
and report where values were stored. Relationship suggestions disclose only
records the caller may read.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.api.access.oauth_mcp_support import no_admission_maintenance  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PERSON_PROPERTIES = [
    {"name": "given_name", "type": "string"},
    {"name": "location", "type": "string", "temporal": True},
    {"name": "headcount", "type": "number", "temporal": True},
    {"name": "employer", "type": "string"},
]


def _seed_types(session: Session, project: Project) -> None:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(
        EntityTypeDefinition(
            **scoped, name="person", display_name="Person", properties=PERSON_PROPERTIES
        )
    )
    session.add(EntityTypeDefinition(**scoped, name="organization", display_name="Organization"))
    session.commit()


def _create(
    client: TestClient, project: Project, name: str, properties: dict[str, Any], **extra: Any
):
    return client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": extra.pop("entity_type", "person"),
            "canonical_name": name,
            "properties": properties,
            **extra,
        },
    )


def _observations(session: Session, entity_id: uuid.UUID) -> list[EntityTimeSeriesObservation]:
    session.expire_all()
    return list(
        session.exec(
            select(EntityTimeSeriesObservation)
            .where(EntityTimeSeriesObservation.entity_id == entity_id)
            .order_by(col(EntityTimeSeriesObservation.valid_from))
            .execution_options(include_all_project_branches=True)
        )
    )


def _entities_named(session: Session, project: Project, name: str) -> list[Entity]:
    session.expire_all()
    return list(
        session.exec(
            select(Entity)
            .where(Entity.project_id == project.id)
            .where(Entity.canonical_name == name)
            .execution_options(include_all_project_branches=True)
        )
    )


def test_create_refuses_a_flat_value_for_a_temporal_property(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    response = _create(admin_client, project, "Ada", {"location": "Madison, WI"})
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "'location'" in detail and "time-varying" in detail
    assert '"location": {"value": "Madison, WI", "valid_from"' in detail
    assert "insert_entity_timeseries_observations" in detail
    assert "/timeseries/location/observations" in detail
    assert str(project.id) in detail
    assert "ask the user" in detail
    assert _entities_named(db_session, project, "Ada") == []


def test_create_stores_dated_values_as_observations_and_reports_them(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    response = _create(
        admin_client,
        project,
        "Ada",
        {
            "given_name": "Ada",
            "location": [
                {"value": "Austin, TX", "valid_from": "2019-06-01", "valid_to": "2022-12-31"},
                {"value": "Denver, CO", "valid_from": "2023", "evidence": "Profile page"},
            ],
            "headcount": {"value": 12, "valid_from": "2024-01-01T00:00:00Z"},
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    stored = body["stored"]
    assert stored["properties"] == ["given_name"]
    observations = stored["timeseries_observations"]
    assert [(o["property_name"], o["value"], o["created"]) for o in observations] == [
        ("location", "Austin, TX", True),
        ("location", "Denver, CO", True),
        ("headcount", 12, True),
    ]
    entity_id = uuid.UUID(body["id"])
    rows = _observations(db_session, entity_id)
    assert {str(row.id) for row in rows} == {o["observation_id"] for o in observations}
    denver = next(row for row in rows if row.value == "Denver, CO")
    # A bare year opens at the start of that year; nothing was defaulted.
    assert denver.valid_from is not None and denver.valid_from.isoformat().startswith("2023-01-01")
    assert denver.valid_to is None
    assert denver.evidence == "Profile page"
    austin = next(row for row in rows if row.value == "Austin, TX")
    assert austin.evidence == "Dated value written through create_entity."
    entity = db_session.get(Entity, entity_id)
    assert entity is not None
    # The flat property landed as a property; the latest dated value is the
    # shadow every scalar read already uses.
    assert entity.properties["given_name"] == "Ada"
    assert entity.properties["location"] == "Denver, CO"


def test_missing_valid_from_is_refused_and_never_defaulted(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    response = _create(admin_client, project, "Ada", {"location": {"value": "Austin, TX"}})
    assert response.status_code == 422, response.text
    assert "no valid_from" in response.json()["detail"]
    unknown = _create(
        admin_client,
        project,
        "Ada",
        {"location": {"value": "Austin, TX", "valid_from": "2020-01-01", "since": "x"}},
    )
    assert unknown.status_code == 422 and "unknown key" in unknown.json()["detail"]
    backwards = _create(
        admin_client,
        project,
        "Ada",
        {"location": {"value": "Austin", "valid_from": "2021-01-01", "valid_to": "2020-01-01"}},
    )
    assert backwards.status_code == 422 and "after valid_to" in backwards.json()["detail"]
    assert _entities_named(db_session, project, "Ada") == []


def test_non_temporal_properties_are_unchanged(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    # The dated shape on a property that is not temporal is not lifted out: an
    # undeclared property is refused until it is declared, and a declared
    # string refuses a mapping.
    dated_shape = {"value": "x", "valid_from": "2020-01-01"}
    response = _create(
        admin_client, project, "Globex", {"extra": dated_shape}, entity_type="organization"
    )
    assert response.status_code == 422 and "not declared" in response.json()["detail"]
    undeclared = _create(admin_client, project, "Ada", {"given_name": "Ada", "extra": "x"})
    assert undeclared.status_code == 422 and "not declared" in undeclared.json()["detail"]
    refused = _create(admin_client, project, "Bo", {"employer": dated_shape})
    assert refused.status_code == 422 and "declared 'string'" in refused.json()["detail"]


def test_profile_edit_refuses_flat_and_stores_dated_values_idempotently(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    created = _create(admin_client, project, "Ada", {"given_name": "Ada"})
    entity_id = created.json()["id"]
    url = f"/api/ontology/entities/{entity_id}/profile"

    flat = admin_client.patch(url, json={"properties": {"location": "Austin"}})
    assert flat.status_code == 422, flat.text
    assert (
        f"/api/ontology/entities/{entity_id}/timeseries/location/observations"
        in (flat.json()["detail"])
    )

    dated = {"location": {"value": "Austin", "valid_from": "2020-01-01"}, "given_name": "A."}
    first = admin_client.patch(url, json={"properties": dated, "corrects": ["given_name"]})
    assert first.status_code == 200, first.text
    report = first.json()["stored"]
    assert report["properties"] == ["given_name"]
    assert [o["created"] for o in report["timeseries_observations"]] == [True]
    assert first.json()["properties"]["location"] == "Austin"
    assert first.json()["properties"]["given_name"] == "A."

    retry = admin_client.patch(url, json={"properties": dated})
    assert retry.status_code == 200, retry.text
    again = retry.json()["stored"]["timeseries_observations"]
    assert [o["created"] for o in again] == [False]
    assert again[0]["observation_id"] == report["timeseries_observations"][0]["observation_id"]
    assert len(_observations(db_session, uuid.UUID(entity_id))) == 1

    only_dated = admin_client.patch(
        url, json={"properties": {"headcount": {"value": 3, "valid_from": "2021-05-01"}}}
    )
    assert only_dated.status_code == 200, only_dated.text
    assert only_dated.json()["stored"]["properties"] == []


def test_a_value_stored_flat_before_the_flag_stays_and_null_clears_it(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    legacy = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Legacy",
        properties={"location": "Old Town"},
    )
    db_session.add(legacy)
    db_session.commit()
    read = admin_client.get(f"/api/ontology/entities/{legacy.id}")
    assert read.status_code == 200 and read.json()["properties"]["location"] == "Old Town"
    cleared = admin_client.patch(
        f"/api/ontology/entities/{legacy.id}/profile", json={"properties": {"location": None}}
    )
    assert cleared.status_code == 200, cleared.text


def test_relationship_hint_is_present_for_a_name_match_and_absent_otherwise(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    acme = _create(admin_client, project, "Acme  Corp", {}, entity_type="organization")
    assert acme.status_code == 201, acme.text
    acme_id = acme.json()["id"]

    linked = _create(admin_client, project, "Ada", {"employer": "acme corp"})
    assert linked.status_code == 201, linked.text
    hints = linked.json()["hints"]
    assert len(hints) == 1
    hint = hints[0]
    assert hint["kind"] == "relationship_suggestion"
    assert hint["property_name"] == "employer" and hint["value"] == "acme corp"
    assert [m["entity_id"] for m in hint["matches"]] == [acme_id]
    assert "create_relationship" in hint["message"] and "valid_from" in hint["message"]

    by_id = admin_client.patch(
        f"/api/ontology/entities/{linked.json()['id']}/profile",
        json={"properties": {"employer": acme_id}, "corrects": ["employer"]},
    )
    assert by_id.status_code == 200, by_id.text
    assert [m["entity_id"] for m in by_id.json()["hints"][0]["matches"]] == [acme_id]

    unlinked = _create(admin_client, project, "Bo", {"employer": "Initech", "given_name": "Bo"})
    assert unlinked.status_code == 201 and unlinked.json()["hints"] == []
    # A value equal to the entity's own name is not a link.
    own = _create(admin_client, project, "Cy", {"given_name": "Cy"})
    assert own.json()["hints"] == []


def test_bulk_edit_applies_each_item_on_its_own(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    ids = [_create(admin_client, project, n, {"given_name": n}).json()["id"] for n in "ABC"]
    _create(admin_client, project, "Globex", {}, entity_type="organization")
    response = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={
            "items": [
                {"entity_id": ids[0], "properties": {"location": "Flat"}},
                {
                    "entity_id": ids[1],
                    "properties": {"location": {"value": "Dated", "valid_from": "2022-02-02"}},
                },
                {"entity_id": ids[2], "properties": {"employer": "Globex"}},
            ]
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    statuses = [(r["ok"], r["status"]) for r in body["results"]]
    assert statuses == [(False, 422), (True, 200), (True, 200)]
    assert "time-varying" in body["results"][0]["error"]
    assert body["results"][1]["profile"]["stored"]["timeseries_observations"][0]["value"] == (
        "Dated"
    )
    assert [(h["entity_id"], h["property_name"]) for h in body["hints"]] == [(ids[2], "employer")]
    assert _observations(db_session, uuid.UUID(ids[0])) == []
    assert len(_observations(db_session, uuid.UUID(ids[1]))) == 1


def test_temporal_geo_binding_takes_dated_positions_and_places_from_history(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    created_type = admin_client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "vehicle",
            "display_name": "Vehicle",
            "properties": [
                {"name": "lat", "type": "number"},
                {"name": "lon", "type": "number"},
            ],
            "geo_binding": {
                "kind": "lat_lon",
                "lat_property": "lat",
                "lon_property": "lon",
                "temporal": True,
            },
        },
    )
    assert created_type.status_code in (200, 201), created_type.text
    assert created_type.json()["geo_binding"]["temporal"] is True

    flat = _create(
        admin_client, project, "Truck 1", {"lat": 43.07, "lon": -89.4}, entity_type="vehicle"
    )
    assert flat.status_code == 422 and "'lat'" in flat.json()["detail"]

    dated = _create(
        admin_client,
        project,
        "Truck 1",
        {
            "lat": [
                {"value": 41.88, "valid_from": "2026-01-01T08:00:00Z"},
                {"value": 43.07, "valid_from": "2026-01-01T12:00:00Z"},
            ],
            "lon": [
                {"value": -87.63, "valid_from": "2026-01-01T08:00:00Z"},
                {"value": -89.40, "valid_from": "2026-01-01T12:00:00Z"},
            ],
        },
        entity_type="vehicle",
    )
    assert dated.status_code == 201, dated.text
    assert len(dated.json()["stored"]["timeseries_observations"]) == 4
    db_session.expire_all()
    position = db_session.exec(
        select(EntityGeoPosition).where(
            EntityGeoPosition.entity_id == uuid.UUID(dated.json()["id"])
        )
    ).one()
    assert position.placement_status == "placed"
    assert (position.lat, position.lon) == (43.07, -89.40)


@pytest.mark.usefixtures("no_admission_maintenance")
def test_mcp_tool_call_gets_the_same_refusal(client: TestClient, db_session: Session) -> None:
    from backend.tests.api.access.oauth_mcp_support import issue_key, make_project, make_user

    person = make_user(db_session)
    project = make_project(db_session, person)
    _seed_types(db_session, project)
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
                        "entity_type": "person",
                        "canonical_name": "Ada",
                        "properties": {"location": "Madison, WI"},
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
    assert "time-varying" in text and "insert_entity_timeseries_observations" in text
    tools = client.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    ).json()["result"]["tools"]
    described = {t["name"]: t["description"] for t in tools}
    for name in ("create_entity", "update_entity_profile", "update_entity_profiles_batch"):
        assert "temporal" in described[name] and "valid_from" in described[name], name
    initialize = client.post(
        "/api/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        },
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    ).json()["result"]["instructions"]
    assert "Never invent or default a date" in initialize


def test_a_hint_never_names_a_record_the_caller_may_not_read(
    admin_client: TestClient, db_session: Session, project: Project, normal_user
) -> None:
    from backend.tests.support.guest_access import define_dimension, restrict_record

    _seed_types(db_session, project)
    sealed = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Sealed Holdings",
    )
    db_session.add(sealed)
    db_session.commit()
    sealed_id = sealed.id
    sealing = define_dimension(db_session, project, "sealing", ["pii"])
    restrict_record(db_session, sealing, "entities", sealed_id, "pii")
    db_session.commit()
    assert admin_client.get(f"/api/ontology/entities/{sealed_id}").status_code == 404
    response = _create(admin_client, project, "Ada", {"employer": "Sealed Holdings"})
    assert response.status_code == 201, response.text
    assert response.json()["hints"] == []


def test_explicit_observation_times_are_preserved_on_replay(admin_client, db_session, project):
    _seed_types(db_session, project)
    created = _create(admin_client, project, "Observer", {"given_name": "Observer"})
    assert created.status_code == 201
    entity_id = created.json()["id"]
    for observed in ("2020-02-01", "2020-03-01", "2020-02-01"):
        response = admin_client.patch(
            f"/api/ontology/entities/{entity_id}/profile",
            json={
                "properties": {
                    "location": {
                        "value": "Austin",
                        "valid_from": "2020-01-01",
                        "observed_at": observed,
                        "evidence": "Town register",
                    }
                }
            },
        )
        assert response.status_code == 200, response.text
    rows = _observations(db_session, uuid.UUID(entity_id))
    assert {row.observed_at.date().isoformat() for row in rows} == {"2020-02-01", "2020-03-01"}
    assert len(rows) == 2
