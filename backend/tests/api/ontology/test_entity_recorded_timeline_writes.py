"""Properties the data already records as history are dated even when the type is silent.

A type can lag its data: a person's location and occupation are held as dated
observations, or as a DataTable mapping's time series, while the type never
marked them temporal. A flat write there would replace the timeline's
latest-value shadow with a value no timeline holds, so the write path refuses
it the way it refuses a flat value for a declared temporal property.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.tests.api.access.oauth_mcp_support import no_admission_maintenance  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

# Nothing here is temporal: the history below is what makes location and
# cohort_status time-varying.
PERSON_PROPERTIES = [
    {"name": "given_name", "type": "string"},
    {"name": "location", "type": "string"},
    {"name": "employer", "type": "string"},
]


def _seed(session: Session, project: Project) -> Entity:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(
        EntityTypeDefinition(
            **scoped, name="person", display_name="Person", properties=PERSON_PROPERTIES
        )
    )
    session.add(
        EntityTypeDefinition(
            **scoped,
            name="organization",
            display_name="Organization",
            properties=[{"name": "location", "type": "string"}],
        )
    )
    alumnus = Entity(**scoped, entity_type="person", canonical_name="Alumnus")
    session.add(alumnus)
    session.flush()
    for name, value in (("location", "Detroit, MI"), ("cohort_status", "Graduate")):
        session.add(
            EntityTimeSeriesObservation(
                **scoped,
                entity_id=alumnus.id,
                property_name=name,
                observed_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
                valid_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
                value=value,
                value_type="string",
                deduplication_key=uuid.uuid4().hex,
                evidence="Alumni roster",
            )
        )
    session.commit()
    return alumnus


def _create(client: TestClient, project: Project, properties: dict[str, Any], **extra: Any):
    return client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": extra.pop("entity_type", "person"),
            "canonical_name": extra.pop("canonical_name", "New Student"),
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
            .order_by(col(EntityTimeSeriesObservation.property_name))
            .execution_options(include_all_project_branches=True)
        )
    )


def test_create_refuses_flat_for_a_declared_property_the_type_records_as_history(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    response = _create(admin_client, project, {"location": "Madison, WI"})
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "'location'" in detail and "time-varying" in detail
    assert "already records it as dated history on 'person' entities" in detail
    assert "'temporal': true" in detail and "update_entity_type" in detail
    assert '"location": {"value": "Madison, WI", "valid_from"' in detail
    assert "ask the user" in detail


def test_create_refuses_flat_for_an_undeclared_property_with_recorded_history(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    response = _create(admin_client, project, {"cohort_status": "Current student"})
    assert response.status_code == 422, response.text
    assert "'cohort_status'" in response.json()["detail"]


def test_dated_values_for_recorded_properties_land_as_observations(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    response = _create(
        admin_client,
        project,
        {
            "given_name": "Ada",
            "location": {"value": "Madison, WI", "valid_from": "2026-08-25"},
            "cohort_status": {
                "value": "Current student",
                "valid_from": "2026-08-25",
                "evidence": "Fall 2026 roster",
            },
        },
    )
    assert response.status_code == 201, response.text
    stored = response.json()["stored"]
    assert stored["properties"] == ["given_name"]
    assert sorted(o["property_name"] for o in stored["timeseries_observations"]) == [
        "cohort_status",
        "location",
    ]
    entity_id = uuid.UUID(response.json()["id"])
    rows = _observations(db_session, entity_id)
    assert [(row.property_name, row.value) for row in rows] == [
        ("cohort_status", "Current student"),
        ("location", "Madison, WI"),
    ]
    entity = db_session.get(Entity, entity_id)
    assert entity is not None
    assert entity.properties["location"] == "Madison, WI"


def test_profile_edit_refuses_a_flat_overwrite_of_a_recorded_timeline(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    alumnus = _seed(db_session, project)
    url = f"/api/ontology/entities/{alumnus.id}/profile"
    flat = admin_client.patch(url, json={"properties": {"location": "Chicago, IL"}})
    assert flat.status_code == 422, flat.text
    assert "dated history" in flat.json()["detail"]
    dated = admin_client.patch(
        url,
        json={"properties": {"location": {"value": "Chicago, IL", "valid_from": "2026-10-01"}}},
    )
    assert dated.status_code == 200, dated.text
    assert [row.value for row in _observations(db_session, alumnus.id)].count("Chicago, IL") == 1
    # Clearing still passes: it overwrites no history.
    cleared = admin_client.patch(url, json={"properties": {"employer": None}})
    assert cleared.status_code == 200, cleared.text


def test_bulk_edit_refuses_only_the_item_that_flattens_a_timeline(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    alumnus = _seed(db_session, project)
    other = _create(admin_client, project, {"employer": "Acme"}, canonical_name="Other")
    assert other.status_code == 201, other.text
    response = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={
            "items": [
                {"entity_id": str(alumnus.id), "properties": {"location": "Chicago, IL"}},
                {
                    "entity_id": other.json()["id"],
                    "properties": {"employer": "Initech"},
                    "corrects": ["employer"],
                },
            ]
        },
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [(r["ok"], r["status"]) for r in results] == [(False, 422), (True, 200)]
    assert "dated history" in results[0]["error"]


def test_history_on_another_type_does_not_make_a_property_time_varying(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    response = _create(
        admin_client,
        project,
        {"location": "Madison, WI"},
        entity_type="organization",
        canonical_name="Org",
    )
    assert response.status_code == 201, response.text


def test_a_time_series_mapping_makes_its_properties_time_varying(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Employment history",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "person_id", "type": "TEXT"}],
        row_count=0,
    )
    db_session.add(table)
    db_session.flush()
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            status="active",
            name="Employment history mapping",
            schema_fingerprint="fixture",
            mapping_config={
                "entity_type": "person",
                "identity_columns": ["person_id"],
                "aggregation": "time_series",
                "time_series_properties": [
                    {
                        "property": "employer",
                        "timestamp_column": "as_of",
                        "value_column": "employer",
                        "value_type": "string",
                    }
                ],
            },
        )
    )
    db_session.commit()
    response = _create(admin_client, project, {"employer": "Acme"})
    assert response.status_code == 422, response.text
    assert "'employer'" in response.json()["detail"]


@pytest.mark.usefixtures("no_admission_maintenance")
def test_mcp_create_entity_gets_the_recorded_history_refusal(
    client: TestClient, db_session: Session
) -> None:
    from backend.tests.api.access.oauth_mcp_support import issue_key, make_project, make_user

    person = make_user(db_session)
    project = make_project(db_session, person)
    _seed(db_session, project)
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
                        "canonical_name": "New Student",
                        "properties": {"cohort_status": "Current student"},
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
    assert "dated history" in text and "insert_entity_timeseries_observations" in text
    tools = client.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    ).json()["result"]["tools"]
    described = {t["name"]: t["description"] for t in tools}
    for name in ("create_entity", "update_entity_profile", "update_entity_profiles_batch"):
        assert "already recorded as dated history" in described[name], name


def test_history_only_on_another_branch_does_not_make_a_property_time_varying_on_main(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.modules.ontology.timeseries.definitions import observed_timeseries_properties

    _seed(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"timeline-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    db_session.commit()
    with selected_branch_scope(branch.id):
        branch_person = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name="Branch person",
        )
        db_session.add(branch_person)
        db_session.flush()
        db_session.add(
            EntityTimeSeriesObservation(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_id=branch_person.id,
                property_name="employer",
                observed_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
                valid_from=datetime(2025, 1, 1, tzinfo=timezone.utc),
                value="Branch Co",
                value_type="string",
                deduplication_key=uuid.uuid4().hex,
                evidence="Branch-only history",
            )
        )
        db_session.commit()
    assert (
        observed_timeseries_properties(
            db_session,
            project_id=project.id,
            entity_type="person",
            property_names=["employer"],
            tenant_id=project.tenant_id,
        )
        == {}
    )
    response = _create(admin_client, project, {"employer": "Acme"})
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("path", ["single", "set_based"])
def test_a_stale_override_never_masks_a_timeline_in_the_profile(
    admin_client: TestClient, db_session: Session, project: Project, path: str
) -> None:
    from backend.models.knowledge.entity_profiles import EntityProfile
    from backend.modules.ontology.entity_profiles.native_bulk import (
        materialize_profiles_set_based,
    )
    from backend.modules.ontology.entity_profiles.service import materialize_entity_profile

    _seed(db_session, project)
    created = _create(
        admin_client,
        project,
        {
            "employer": "Acme",
            "location": {"value": "Madison, WI", "valid_from": "2026-08-25"},
        },
    )
    assert created.status_code == 201, created.text
    entity_id = uuid.UUID(created.json()["id"])
    edited = admin_client.patch(
        f"/api/ontology/entities/{entity_id}/profile", json={"summary": "Fall 2026 student"}
    )
    assert edited.status_code == 200, edited.text
    db_session.expire_all()
    profile = db_session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == entity_id)
    ).one()
    # Written before flat writes to a timeline were refused.
    profile.user_overrides = {
        **(profile.user_overrides or {}),
        "properties": {"location": "Stale City", "employer": "Initech"},
    }
    db_session.add(profile)
    db_session.commit()
    entity = db_session.get(Entity, entity_id)
    assert entity is not None
    if path == "single":
        materialize_entity_profile(db_session, entity, generate_llm_summary=False)
    else:
        materialize_profiles_set_based(db_session, [entity_id])
    db_session.commit()
    db_session.expire_all()
    profile = db_session.exec(
        select(EntityProfile).where(EntityProfile.entity_id == entity_id)
    ).one()
    assert profile.profile_properties["location"] == "Madison, WI"
    # A real flat edit still wins, and the stored override is kept as the record.
    assert profile.profile_properties["employer"] == "Initech"
    assert profile.user_overrides["properties"]["location"] == "Stale City"
