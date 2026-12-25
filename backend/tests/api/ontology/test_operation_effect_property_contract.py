"""An action effect writes entity properties under the same contract as an API write.

- a value the declared type cannot hold (``"Yes"`` for a boolean) fails the
  run, and nothing the run would have written survives;
- a value the type accepts is stored normalized (``"true"`` becomes ``True``);
- a time-varying property is recorded as dated history, one entry per run,
  with the latest value current and no conflict reported between them;
- a literal the type can never hold, or a dated binding for a property that
  holds one value, is refused when the operation type is defined.

These drive the REST routes an operator and an agent use.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.auth.tokens import issue_token_pair
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_profiles.service import materialize_entity_profile
from backend.modules.ontology.timeseries.native_shadow import shadowed_names

pytestmark = pytest.mark.integration

TYPES = "/api/ontology/operation-types"
RUNS = "/api/ontology/operation-runs"
UNGATED = {"requires_approval": False, "allow_auto_execute": True}
CASE_PROPERTIES = [
    {"name": "approved", "type": "boolean", "temporal": False},
    {"name": "note", "type": "string", "temporal": False},
    {"name": "stage", "type": "string", "temporal": True},
]


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}


@pytest.fixture
def case(db_session: Session, project: Project) -> Entity:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    db_session.add(
        EntityTypeDefinition(
            **scoped,
            name="vendor_case",
            display_name="Vendor case",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "open",
                "states": [{"name": "open", "display_name": "Open"}],
            },
            properties=CASE_PROPERTIES,
        )
    )
    entity = Entity(
        **scoped,
        entity_type="vendor_case",
        canonical_name=f"Case {uuid.uuid4().hex[:6]}",
        properties={"note": "opened"},
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def _define(
    client: TestClient,
    admin_user: User,
    project: Project,
    properties: dict[str, Any],
    *,
    parameters: dict[str, Any] | None = None,
):
    return client.post(
        TYPES,
        headers=_auth(admin_user),
        json={
            "project_id": str(project.id),
            "name": f"update_case_{uuid.uuid4().hex[:6]}",
            "display_name": "Update case",
            "target_entity_type": "vendor_case",
            "parameter_schema": {
                "type": "object",
                "properties": parameters or {},
            },
            "approval_policy": UNGATED,
            "effect_schema": {
                "version": 1,
                "effects": [{"kind": "update_target_properties", "properties": properties}],
            },
        },
    )


def _operation(
    client: TestClient,
    admin_user: User,
    project: Project,
    properties: dict[str, Any],
    parameters: dict[str, Any],
) -> str:
    response = _define(client, admin_user, project, properties, parameters=parameters)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _execute(client: TestClient, admin_user: User, operation_id: str, target: Entity, params: dict):
    created = client.post(
        RUNS,
        headers=_auth(admin_user),
        json={
            "operation_type_id": operation_id,
            "target_entity_id": str(target.id),
            "parameters": params,
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    executed = client.post(f"{RUNS}/{run_id}/execute", headers=_auth(admin_user))
    return run_id, executed


def _entity(db_session: Session, target: Entity) -> Entity:
    db_session.expire_all()
    entity = db_session.get(Entity, target.id)
    assert entity is not None
    return entity


def _history(db_session: Session, target: Entity, name: str) -> list[EntityTimeSeriesObservation]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(EntityTimeSeriesObservation)
            .where(col(EntityTimeSeriesObservation.entity_id) == target.id)
            .where(col(EntityTimeSeriesObservation.property_name) == name)
            .order_by(col(EntityTimeSeriesObservation.valid_from))
        )
    )


def _run(db_session: Session, run_id: str) -> OntologyOperationRun:
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, uuid.UUID(run_id))
    assert run is not None
    return run


STRINGS = {"approved": {"type": "string"}, "stage": {"type": "string"}}


def test_a_boolean_the_type_cannot_hold_fails_the_run_with_no_writes(
    client: TestClient, db_session: Session, project: Project, admin_user: User, case: Entity
) -> None:
    operation = _operation(
        client,
        admin_user,
        project,
        {
            "note": "reviewed",
            "stage": {"parameter": "stage"},
            "approved": {"parameter": "approved"},
        },
        STRINGS,
    )
    run_id, executed = _execute(
        client, admin_user, operation, case, {"approved": "Yes", "stage": "Review"}
    )

    assert executed.status_code == 409, executed.text
    detail = executed.json()["detail"]
    assert "'approved'" in detail and '"Yes"' in detail and "boolean" in detail
    run = _run(db_session, run_id)
    assert run.status == "failed"
    assert "'approved'" in str(run.error)
    entity = _entity(db_session, case)
    assert entity.properties == {"note": "opened"}
    assert _history(db_session, case, "stage") == []
    assert (
        db_session.scalars(
            select(OntologyPropertyProvenance).where(
                col(OntologyPropertyProvenance.entity_id) == case.id
            )
        ).all()
        == []
    )


def test_a_boolean_the_type_accepts_is_stored_as_a_real_bool(
    client: TestClient, db_session: Session, project: Project, admin_user: User, case: Entity
) -> None:
    operation = _operation(
        client, admin_user, project, {"approved": {"parameter": "approved"}}, STRINGS
    )
    _, executed = _execute(client, admin_user, operation, case, {"approved": "true"})

    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "succeeded"
    assert _entity(db_session, case).properties["approved"] is True


def test_a_time_varying_property_set_twice_keeps_both_values_as_dated_history(
    client: TestClient, db_session: Session, project: Project, admin_user: User, case: Entity
) -> None:
    operation = _operation(client, admin_user, project, {"stage": {"parameter": "stage"}}, STRINGS)
    first_id, first = _execute(client, admin_user, operation, case, {"stage": "Review"})
    assert first.status_code == 200, first.text
    second_id, second = _execute(client, admin_user, operation, case, {"stage": "Approved"})
    assert second.status_code == 200, second.text

    history = _history(db_session, case, "stage")
    assert [row.value for row in history] == ["Review", "Approved"]
    first_run, second_run = _run(db_session, first_id), _run(db_session, second_id)
    assert first_run.executed_at is not None and second_run.executed_at is not None
    # Each value holds from the moment its run applied its effects.
    assert history[0].valid_from is not None and history[1].valid_from is not None
    assert first_run.created_at <= history[0].valid_from <= first_run.executed_at
    assert second_run.created_at <= history[1].valid_from <= second_run.executed_at
    assert [row.source_locator["operation_run_id"] for row in history] == [first_id, second_id]

    entity = _entity(db_session, case)
    assert entity.properties["stage"] == "Approved"
    assert "stage" in shadowed_names(entity)

    profile = materialize_entity_profile(db_session, entity, generate_llm_summary=False)
    assert profile.conflicts == []
    stage = next(group for group in profile.claim_groups if group["property_name"] == "stage")
    assert stage["has_conflict"] is False
    summaries = profile.provenance_summary["property_summaries"]
    assert summaries["stage"]["has_conflict"] is False
    statuses = sorted(
        row.status
        for row in db_session.scalars(
            select(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.entity_id) == case.id)
            .where(col(OntologyPropertyProvenance.property_name) == "stage")
        )
    )
    # The first run's claim is superseded by the second, not left to disagree with it.
    assert statuses == ["active", "stale"]


def test_one_action_writing_dated_and_flat_properties_announces_one_change(
    client: TestClient, db_session: Session, project: Project, admin_user: User, case: Entity
) -> None:
    """A property_changed rule fires once per action, not once per write kind."""

    operation = _operation(
        client,
        admin_user,
        project,
        {"stage": {"parameter": "stage"}, "note": {"parameter": "note"}},
        {"stage": {"type": "string"}, "note": {"type": "string"}},
    )
    _, executed = _execute(
        client, admin_user, operation, case, {"stage": "Review", "note": "checked"}
    )
    assert executed.status_code == 200, executed.text

    db_session.expire_all()
    events = list(
        db_session.exec(
            select(DomainEvent)
            .where(DomainEvent.verb == "ontology.object.property_changed")
            .where(DomainEvent.asset_id == case.id)
        ).all()
    )
    assert len(events) == 1
    assert events[0].payload["changed"] == ["note", "stage"]


def test_an_effect_can_bind_when_a_time_varying_value_began(
    client: TestClient, db_session: Session, project: Project, admin_user: User, case: Entity
) -> None:
    operation = _operation(
        client,
        admin_user,
        project,
        {"stage": {"value": {"parameter": "stage"}, "valid_from": {"parameter": "since"}}},
        {**STRINGS, "since": {"type": "string"}},
    )
    _, executed = _execute(
        client, admin_user, operation, case, {"stage": "Review", "since": "2026-03-02"}
    )

    assert executed.status_code == 200, executed.text
    [row] = _history(db_session, case, "stage")
    assert row.value == "Review"
    assert row.valid_from == datetime(2026, 3, 2, tzinfo=timezone.utc)
    assert _entity(db_session, case).properties["stage"] == "Review"


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        ({"approved": "Yes"}, ["properties.approved", '"Yes"', "boolean"]),
        (
            {"note": {"value": "reviewed", "valid_from": {"run": "executed_at"}}},
            ["properties.note", "not time-varying"],
        ),
        (
            {"stage": {"value": "Review", "valid_from": "someday"}},
            ["properties.stage.valid_from"],
        ),
    ],
)
def test_a_binding_the_type_can_never_honor_is_refused_when_defined(
    client: TestClient,
    project: Project,
    admin_user: User,
    case: Entity,
    properties: dict[str, Any],
    expected: list[str],
) -> None:
    response = _define(client, admin_user, project, properties)

    assert response.status_code in {400, 409, 422}, response.text
    detail = str(response.json()["detail"])
    for fragment in expected:
        assert fragment in detail
