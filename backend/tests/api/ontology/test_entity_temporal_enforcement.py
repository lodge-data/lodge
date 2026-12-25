"""Writes must represent time-varying facts as dated history; misrepresentations are refused.

- an undeclared property is refused on every type until the type declares it;
- every new property added to a type must state ``temporal`` explicitly;
- a flat value that would replace a different one is refused unless the write
  names it in ``corrects`` (a mistake); a change over time is written dated;
- clearing a value that is the latest point of the entity's own history is
  refused (and never applied by any writer);
- a dated value whose ``valid_from`` is the instant the source was read is
  refused, on every dated write surface.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.api.access.oauth_mcp_support import no_admission_maintenance  # noqa: F401
from backend.tests.api.ontology.test_entity_recorded_timeline_writes import (
    _create,
    _observations,
    _seed,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _patch_type(client: TestClient, project: Project, row: EntityTypeDefinition, props: list):
    return client.patch(
        f"/api/admin/entity-types/{row.id}",
        params={"project_id": str(project.id)},
        json={"properties": props},
    )


def test_an_undeclared_property_is_refused_on_every_type(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    for entity_type, properties in (
        ("person", {"roster_term": "Fall 2026"}),
        ("organization", {"founded": "1990"}),
    ):
        response = _create(
            admin_client, project, properties, entity_type=entity_type, canonical_name="Rec"
        )
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        name = next(iter(properties))
        assert f"'{name}' is not declared on entity type '{entity_type}'" in detail
        assert "update_entity_type" in detail and "'temporal'" in detail


def test_replacing_a_value_says_whether_it_was_a_mistake_or_a_change(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    created = _create(admin_client, project, {"employer": "Acme"})
    assert created.status_code == 201, created.text
    entity_id = created.json()["id"]
    url = f"/api/ontology/entities/{entity_id}/profile"
    refused = admin_client.patch(url, json={"properties": {"employer": "Globex"}})
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert "'Globex'" in detail and "Acme" not in detail
    assert "'corrects'" in detail and "record_entity_property_change" in detail
    db_session.expire_all()
    entity = db_session.get(Entity, uuid.UUID(entity_id))
    assert entity is not None and entity.properties["employer"] == "Acme"
    bulk = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={"items": [{"entity_id": entity_id, "properties": {"employer": "Globex"}}]},
    )
    assert [(r["ok"], r["status"]) for r in bulk.json()["results"]] == [(False, 422)]
    corrected = admin_client.patch(
        url, json={"properties": {"employer": "Acme Corp"}, "corrects": ["employer"]}
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["properties"]["employer"] == "Acme Corp"
    retyped = admin_client.patch(url, json={"properties": {"employer": "  acme corp "}})
    assert retyped.status_code == 200, retyped.text


def test_clearing_a_value_shown_from_history_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    created = _create(
        admin_client,
        project,
        {"employer": "Acme", "location": {"value": "Madison, WI", "valid_from": "2026-08-25"}},
    )
    assert created.status_code == 201, created.text
    entity_id = created.json()["id"]
    url = f"/api/ontology/entities/{entity_id}/profile"
    refused = admin_client.patch(url, json={"properties": {"location": None}})
    assert refused.status_code == 422, refused.text
    assert "valid_to" in refused.json()["detail"]
    cleared = admin_client.patch(url, json={"properties": {"employer": None}})
    assert cleared.status_code == 200, cleared.text
    bulk = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={"items": [{"entity_id": entity_id, "properties": {"location": None}}]},
    )
    assert [(r["ok"], r["status"]) for r in bulk.json()["results"]] == [(False, 422)]
    db_session.expire_all()
    entity = db_session.get(Entity, uuid.UUID(entity_id))
    assert entity is not None and entity.properties["location"] == "Madison, WI"


def test_the_overrides_writer_never_applies_a_clear_of_a_history_shadow(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.modules.ontology.entity_profiles.service import (
        update_entity_profile_overrides,
    )

    _seed(db_session, project)
    created = _create(
        admin_client,
        project,
        {"location": {"value": "Madison, WI", "valid_from": "2026-08-25"}},
    )
    entity = db_session.get(Entity, uuid.UUID(created.json()["id"]))
    assert entity is not None
    update_entity_profile_overrides(
        db_session,
        entity,
        actor_id=None,
        authority="system",
        properties={"location": None},
    )
    db_session.commit()
    db_session.expire_all()
    entity = db_session.get(Entity, entity.id)
    assert entity is not None and entity.properties["location"] == "Madison, WI"


def test_a_valid_from_at_the_research_instant_is_refused_on_create(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    properties = {
        "location": {
            "value": "Fairmere, WI",
            "valid_from": "2026-10-18T17:12:13Z",
            "observed_at": "2026-10-18T17:12:13Z",
        }
    }
    _seed(db_session, project)
    response = _create(admin_client, project, properties)
    assert response.status_code == 422, response.text
    assert "records the research rather than the fact" in response.json()["detail"]


def test_a_valid_from_at_the_research_instant_is_refused_on_the_observations_route(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    alumnus = _seed(db_session, project)
    before = len(_observations(db_session, alumnus.id))
    url = f"/api/ontology/entities/{alumnus.id}/timeseries/location/observations"

    def item(valid_from: str | None, value: str) -> dict[str, Any]:
        row: dict[str, Any] = {
            "observed_at": "2026-10-18T17:12:13Z",
            "value": value,
            "value_type": "string",
            "evidence": "Public profile",
        }
        if valid_from is not None:
            row["valid_from"] = valid_from
        return row

    batch = {
        "project_id": str(project.id),
        "observations": [item("2025-07-01", "Milwaukee, WI"), item("2026-10-18T17:12:13Z", "X")],
    }
    refused = admin_client.post(url, json=batch)
    assert refused.status_code == 422, refused.text
    # All or nothing: the valid first item was not written either.
    assert len(_observations(db_session, alumnus.id)) == before
    ok = admin_client.post(
        url,
        json={
            "project_id": str(project.id),
            # A real start date, and a point reading without valid_from, both pass.
            "observations": [item("2025-07-01", "Milwaukee, WI"), item(None, "Chicago, IL")],
        },
    )
    assert ok.status_code == 201, ok.text


def test_a_new_property_on_any_type_must_state_temporal(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    for type_name in ("person", "organization"):
        db_session.expire_all()
        row = (
            db_session.query(EntityTypeDefinition)
            .filter_by(project_id=project.id, name=type_name)
            .one()
        )
        existing = list(row.properties)
        undecided = _patch_type(
            admin_client, project, row, [*existing, {"name": "roster_term", "type": "string"}]
        )
        assert undecided.status_code == 422, undecided.text
        assert "'roster_term'" in undecided.text and "'temporal'" in undecided.text
        decided = _patch_type(
            admin_client,
            project,
            row,
            [
                *existing,
                {"name": "roster_term", "type": "string", "temporal": True},
                {"name": "birthplace", "type": "string", "temporal": False},
            ],
        )
        assert decided.status_code == 200, decided.text


def test_creating_a_type_must_decide_every_property(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    body = {
        "project_id": str(project.id),
        "name": "athlete",
        "display_name": "Athlete",
        "properties": [
            {"name": "team", "type": "string", "temporal": True},
            {"name": "hometown", "type": "string"},
            {"name": "footprint", "type": "geometry"},
        ],
    }
    refused = admin_client.post("/api/admin/entity-types", json=body)
    assert refused.status_code == 422, refused.text
    assert "'hometown'" in refused.text
    body["properties"][1]["temporal"] = False
    created = admin_client.post("/api/admin/entity-types", json=body)
    assert created.status_code == 201, created.text


def test_a_second_record_with_an_existing_name_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    first = _create(admin_client, project, {"given_name": "Alina"}, canonical_name="Alina Joyner")
    assert first.status_code == 201, first.text
    again = _create(admin_client, project, {}, canonical_name="alina joyner")
    assert again.status_code == 409, again.text
    detail = again.json()["detail"]
    assert detail["entity_ids"] == [first.json()["id"]]
    assert "update_entity_profile" in detail["message"]
    namesake = _create(
        admin_client,
        project,
        {},
        canonical_name="Alina Joyner",
        identifiers=[{"namespace": "campus_id", "value": "9087"}],
    )
    assert namesake.status_code == 201, namesake.text


def test_the_duplicate_refusal_names_only_an_entity_the_caller_may_read(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    from backend.tests.support.guest_access import define_dimension, restrict_operation

    _seed(db_session, project)
    first = _create(admin_client, project, {}, canonical_name="Hidden Person")
    assert first.status_code == 201, first.text
    # The caller may read the record but not write it: the duplicate is refused
    # without naming the record it collides with.
    writers = define_dimension(db_session, project, "stewards", ["steward"])
    restrict_operation(
        db_session, writers, "entity", uuid.UUID(first.json()["id"]), "write", "steward"
    )
    db_session.commit()
    again = _create(admin_client, project, {}, canonical_name="Hidden Person")
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["entity_ids"] == []


def _change(client: TestClient, project: Project, entity_id: str, **body: Any):
    return client.post(
        f"/api/ontology/entities/{entity_id}/properties/employer/changes",
        json={"project_id": str(project.id), **body},
    )


def test_a_change_keeps_the_old_value_and_dates_the_new_one(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    created = _create(admin_client, project, {"employer": "Acme"})
    entity_id = created.json()["id"]
    response = _change(
        admin_client,
        project,
        entity_id,
        value="Globex",
        changed_on="2026-03-01T00:00:00Z",
        previous_since="2021-06-01T00:00:00Z",
    )
    assert response.status_code == 201, response.text
    assert response.json()["made_temporal"] is True
    db_session.expire_all()
    person = (
        db_session.query(EntityTypeDefinition).filter_by(project_id=project.id, name="person").one()
    )
    [employer] = [p for p in person.properties if p["name"] == "employer"]
    assert employer["temporal"] is True
    history = sorted(
        (o.value, o.valid_from.date().isoformat(), o.valid_to and o.valid_to.date().isoformat())
        for o in _observations(db_session, uuid.UUID(entity_id))
        if o.property_name == "employer"
    )
    assert history == [("Acme", "2021-06-01", "2026-03-01"), ("Globex", "2026-03-01", None)]
    entity = db_session.get(Entity, uuid.UUID(entity_id))
    assert entity is not None and entity.properties["employer"] == "Globex"


def test_an_old_value_with_no_known_start_holds_just_before_the_change(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    entity_id = _create(admin_client, project, {"employer": "Acme"}).json()["id"]
    response = _change(admin_client, project, entity_id, value="Globex", changed_on="2026-03-01")
    assert response.status_code == 201, response.text
    [old] = [
        o
        for o in _observations(db_session, uuid.UUID(entity_id))
        if o.property_name == "employer" and o.value == "Acme"
    ]
    assert old.valid_from is None and old.observed_at.date().isoformat() == "2026-02-28"
    db_session.expire_all()
    entity = db_session.get(Entity, uuid.UUID(entity_id))
    assert entity is not None and entity.properties["employer"] == "Globex"


def test_making_a_property_time_varying_needs_schema_permission(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    from fastapi import HTTPException

    import backend.api.ontology.entity_property_changes as changes

    allowed = changes.verify_project_capability

    def no_schema_write(session: Any, project_id: Any, user: Any, capability: str) -> Any:
        if capability == "ontology.schema.write":
            raise HTTPException(status_code=403, detail="ontology.schema.write required")
        return allowed(session, project_id, user, capability)

    _seed(db_session, project)
    entity_id = _create(admin_client, project, {"employer": "Acme"}).json()["id"]
    monkeypatch.setattr(changes, "verify_project_capability", no_schema_write)
    refused = _change(admin_client, project, entity_id, value="Globex", changed_on="2026-03-01")
    assert refused.status_code == 403, refused.text
    assert [
        o for o in _observations(db_session, uuid.UUID(entity_id)) if o.property_name == "employer"
    ] == []


def test_there_must_be_a_value_to_change(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    entity_id = _create(admin_client, project, {"given_name": "Ada"}).json()["id"]
    refused = _change(admin_client, project, entity_id, value="Globex", changed_on="2026-03-01")
    assert refused.status_code == 422 and "nothing to change" in refused.json()["detail"]
    backwards = _change(
        admin_client,
        project,
        entity_id,
        value="Globex",
        changed_on="2026-03-01",
        previous_since="2026-04-01",
    )
    assert backwards.status_code == 422


def test_a_change_answers_the_property_write_gate(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """A write-only restriction on the property refuses the change; reads still work."""
    from backend.tests.support.guest_access import define_dimension, restrict_operation

    _seed(db_session, project)
    entity_id = _create(admin_client, project, {"employer": "Acme"}).json()["id"]
    writers = define_dimension(db_session, project, "payroll", ["writer"])
    restrict_operation(
        db_session,
        writers,
        "entity",
        uuid.UUID(entity_id),
        "write",
        "writer",
        property_name="employer",
    )
    db_session.commit()

    refused = _change(admin_client, project, entity_id, value="Globex", changed_on="2026-03-01")
    assert refused.status_code == 403, refused.text
    assert "Globex" not in refused.text and "Acme" not in refused.text
    assert [
        o for o in _observations(db_session, uuid.UUID(entity_id)) if o.property_name == "employer"
    ] == []
    read = admin_client.get(f"/api/ontology/entities/{entity_id}")
    assert read.status_code == 200, read.text
    assert read.json()["properties"]["employer"] == "Acme"
