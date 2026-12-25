"""A retried create-and-execute with one Idempotency-Key applies its effects once.

``POST /api/ontology/operation-runs`` with ``execute: true`` commits the run and
then executes it. Once the run finishes it no longer blocks a new run on its
target, so a client that retried after a timeout used to create a second run
and apply the effects a second time.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, col, func, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project

_RUNS = "/api/ontology/operation-runs"


def _counter(session: Session, project: Project) -> Entity:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="tally",
            display_name="Tally",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "open",
                "states": [{"name": "open", "display_name": "Open"}],
            },
        )
    )
    tally = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="tally",
        canonical_name="Visits",
        properties={"visits": 4},
    )
    session.add(tally)
    session.commit()
    session.refresh(tally)
    return tally


def _increment_type(client: TestClient, project: Project) -> str:
    """Each execution adds one, so a second execution is visible in the value."""

    response = client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "record_visit",
            "display_name": "Record visit",
            "target_entity_type": "tally",
            "execution_adapter": "noop",
            "approval_policy": {"requires_approval": False, "allow_auto_execute": True},
            "effect_schema": {
                "version": 1,
                "effects": [
                    {
                        "kind": "adjust_target_numeric_properties",
                        "adjustments": {"visits": {"value": 1}},
                    }
                ],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _runs(session: Session, operation_type_id: str) -> int:
    return session.scalar(
        select(func.count())
        .select_from(OntologyOperationRun)
        .where(col(OntologyOperationRun.operation_type_id) == uuid.UUID(operation_type_id))
    )


def test_a_retry_with_the_same_key_returns_the_run_and_executes_once(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    tally = _counter(db_session, project)
    type_id = _increment_type(admin_client, project)
    body = {"operation_type_id": type_id, "target_entity_id": str(tally.id), "execute": True}
    key = {"Idempotency-Key": f"visit-{uuid.uuid4()}"}

    first = admin_client.post(_RUNS, json=body, headers=key)
    retry = admin_client.post(_RUNS, json=body, headers=key)

    assert first.status_code == 201, first.text
    assert retry.status_code == 201, retry.text
    assert first.json()["status"] == "succeeded"
    assert retry.json()["id"] == first.json()["id"]
    assert retry.json()["status"] == "succeeded"
    db_session.expire_all()
    assert db_session.get(Entity, tally.id).properties["visits"] == 5
    assert _runs(db_session, type_id) == 1


def test_the_same_key_with_a_different_request_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    tally = _counter(db_session, project)
    type_id = _increment_type(admin_client, project)
    key = {"Idempotency-Key": f"visit-{uuid.uuid4()}"}
    body = {"operation_type_id": type_id, "target_entity_id": str(tally.id), "execute": True}

    assert admin_client.post(_RUNS, json=body, headers=key).status_code == 201
    changed = admin_client.post(_RUNS, json={**body, "execute": False}, headers=key)

    assert changed.status_code == 409, changed.text
    assert "Idempotency-Key was already used" in changed.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Entity, tally.id).properties["visits"] == 5
    assert _runs(db_session, type_id) == 1


def test_without_a_key_each_create_is_a_new_execution(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """The unkeyed behavior the key exists to prevent, kept explicit."""

    tally = _counter(db_session, project)
    type_id = _increment_type(admin_client, project)
    body = {"operation_type_id": type_id, "target_entity_id": str(tally.id), "execute": True}

    assert admin_client.post(_RUNS, json=body).status_code == 201
    assert admin_client.post(_RUNS, json=body).status_code == 201

    db_session.expire_all()
    assert db_session.get(Entity, tally.id).properties["visits"] == 6
    assert _runs(db_session, type_id) == 2


def test_a_key_with_spaces_or_control_characters_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    tally = _counter(db_session, project)
    type_id = _increment_type(admin_client, project)
    body = {"operation_type_id": type_id, "target_entity_id": str(tally.id), "execute": True}

    refused = admin_client.post(_RUNS, json=body, headers={"Idempotency-Key": "two words"})

    assert refused.status_code == 422, refused.text
    assert _runs(db_session, type_id) == 0
