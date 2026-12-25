from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

_EFFECT_SCHEMA = {
    "version": 1,
    "effects": [
        {
            "kind": "update_target_properties",
            "properties": {
                "sent_subject": {"target_property": "subject"},
                "sent_body": {"target_property": "body"},
                "sent_to": {"target_property": "recipient_email"},
            },
        }
    ],
}


def _draft_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="email_draft",
            display_name="Email draft",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "drafted",
                "states": [
                    {"name": "drafted", "display_name": "Drafted"},
                    {"name": "needs_revision", "display_name": "Needs revision"},
                    {"name": "sent", "display_name": "Sent"},
                ],
            },
        )
    )
    session.commit()


def _draft(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="email_draft",
        canonical_name="Welcome email",
        properties={
            "subject": "Hello",
            "body": "Welcome aboard.",
            "recipient_email": "person@example.com",
        },
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _create_send_type(
    admin_client: TestClient,
    project: Project,
    *,
    adapter: str = "noop",
    parameter_schema: dict | None = None,
    review_decisions: list[str] | None = None,
) -> dict:
    policy: dict = {"requires_approval": True, "required_role": "editor"}
    if review_decisions is not None:
        policy["review_decisions"] = review_decisions
    response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "send_approved_email",
            "display_name": "Send approved email",
            "target_entity_type": "email_draft",
            "parameter_schema": parameter_schema or {"type": "object"},
            "allowed_source_states": ["drafted"],
            "resulting_state": "sent",
            "approval_policy": policy,
            "execution_adapter": adapter,
            "effect_schema": _EFFECT_SCHEMA,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_patch_parameters_persists_and_rejects_readonly(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _draft_type(db_session, project)
    draft = _draft(db_session, project)
    operation_type = _create_send_type(
        admin_client,
        project,
        parameter_schema={
            "type": "object",
            "properties": {
                "cc": {"type": "string"},
                "provider_message_id": {"type": "string", "readonly": True},
            },
        },
    )
    run = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_type["id"],
            "target_entity_id": str(draft.id),
            "parameters": {"cc": "cc@example.com"},
        },
    ).json()

    wrong_project = admin_client.patch(
        f"/api/ontology/operation-runs/{run['id']}/parameters?project_id={uuid.uuid4()}",
        json={"parameters": {"cc": "cross-project@example.com"}},
    )
    assert wrong_project.status_code == 404

    edited = admin_client.patch(
        f"/api/ontology/operation-runs/{run['id']}/parameters?project_id={project.id}",
        json={"parameters": {"cc": "new-cc@example.com"}},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["parameters"]["cc"] == "new-cc@example.com"

    rejected = admin_client.patch(
        f"/api/ontology/operation-runs/{run['id']}/parameters",
        json={"parameters": {"provider_message_id": "operator-typed"}},
    )
    assert rejected.status_code == 409
    assert "read-only" in rejected.text


def test_patch_target_properties_persists_and_rejects_non_referenced(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _draft_type(db_session, project)
    draft = _draft(db_session, project)
    operation_type = _create_send_type(admin_client, project)
    run = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_type["id"],
            "target_entity_id": str(draft.id),
        },
    ).json()

    edited = admin_client.patch(
        f"/api/ontology/operation-runs/{run['id']}/target-properties?project_id={project.id}",
        json={"properties": {"subject": "Revised subject"}},
    )
    assert edited.status_code == 200, edited.text
    db_session.refresh(draft)
    assert draft.properties["subject"] == "Revised subject"
    # The read reflects the new value in the editable surface.
    surface = edited.json()["editable_fields"]["target_properties"]
    assert {"subject": "Revised subject"}.items() <= {
        field["name"]: field["value"] for field in surface
    }.items()

    rejected = admin_client.patch(
        f"/api/ontology/operation-runs/{run['id']}/target-properties",
        json={"properties": {"city": "Madison"}},
    )
    assert rejected.status_code == 409
    assert "not editable" in rejected.text


def test_request_revision_endpoint_moves_state_and_terminates(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _draft_type(db_session, project)
    draft = _draft(db_session, project)
    operation_type = _create_send_type(
        admin_client,
        project,
        review_decisions=["approve", "reject", "request_revision"],
    )
    run = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_type["id"],
            "target_entity_id": str(draft.id),
        },
    ).json()
    assert set(run["review_decisions"]) == {"approve", "reject", "request_revision"}

    transitioned = admin_client.post(f"/api/ontology/operation-runs/{run['id']}/request-revision")
    assert transitioned.status_code == 200, transitioned.text
    assert transitioned.json()["status"] == "cancelled"

    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == draft.id)
    ).one()
    assert state.state == "needs_revision"

    events = admin_client.get(f"/api/ontology/operation-runs/{run['id']}/events")
    assert events.status_code == 200, events.text
    assert events.json()[-1]["kind"] == "revision_requested"


def test_request_revision_rejected_when_not_declared(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _draft_type(db_session, project)
    draft = _draft(db_session, project)
    operation_type = _create_send_type(admin_client, project)  # default decisions
    run = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_type["id"],
            "target_entity_id": str(draft.id),
        },
    ).json()
    assert run["review_decisions"] == ["approve", "reject"]

    rejected = admin_client.post(f"/api/ontology/operation-runs/{run['id']}/request-revision")
    assert rejected.status_code == 409
    assert "request_revision" in rejected.text
