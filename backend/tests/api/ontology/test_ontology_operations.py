from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
)

pytestmark = pytest.mark.integration


def _seed_entity(session: Session, project: Project, name: str = "Grace Church") -> Entity:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "drafted", "display_name": "Drafted"},
                ],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name=name,
        properties={"city": "Madison"},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _seed_peer_entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name=name,
        properties={"city": "Madison"},
    )
    session.add(entity)
    session.flush()
    return entity


def test_bulk_operation_review_approves_and_executes_selected_runs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_campaign_email",
        display_name="Send campaign email",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    targets = (entity, _seed_peer_entity(db_session, project, "Second Church"))
    runs = [
        create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=target,
            parameters={"subject": f"Hello {index}"},
            actor_id=admin_user.id,
            proposed_by_kind="agent",
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        for index, target in enumerate(targets)
    ]
    db_session.commit()

    response = admin_client.post(
        "/api/ontology/operation-runs/bulk-review",
        json={
            "project_id": str(project.id),
            "run_ids": [str(run.id) for run in runs],
            "action": "approve_execute",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert body["succeeded"] == 2
    assert body["failed"] == 0
    assert [result["status"] for result in body["results"]] == [
        "succeeded",
        "succeeded",
    ]
    listing = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval"
    )
    assert listing.status_code == 200, listing.text
    assert listing.json() == []


def test_bulk_operation_review_cancels_selected_runs_and_reports_missing_rows(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_campaign_email",
        display_name="Send campaign email",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    targets = (entity, _seed_peer_entity(db_session, project, "Second Church"))
    runs = [
        create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=target,
            actor_id=admin_user.id,
            proposed_by_kind="agent",
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        for target in targets
    ]
    missing_id = uuid.uuid4()
    db_session.commit()

    response = admin_client.post(
        "/api/ontology/operation-runs/bulk-review",
        json={
            "project_id": str(project.id),
            "run_ids": [str(runs[0].id), str(missing_id), str(runs[1].id)],
            "action": "cancel",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    assert body["succeeded"] == 2
    assert body["failed"] == 1
    assert body["results"][1] == {
        "run_id": str(missing_id),
        "ok": False,
        "status": None,
        "error": "operation run not found",
        "run": None,
    }
    listing = admin_client.get(
        f"/api/ontology/operation-runs?project_id={project.id}&status=pending_approval"
    )
    assert listing.status_code == 200, listing.text
    assert listing.json() == []


def test_ontology_operation_api_rejects_cross_project_target(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _seed_entity(db_session, project)
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    other_entity = _seed_entity(db_session, other_project, name="Other Church")

    type_response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "draft_email",
            "display_name": "Draft email",
            "target_entity_type": "church",
            "execution_adapter": "noop",
        },
    )
    assert type_response.status_code == 201, type_response.text

    run_response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": type_response.json()["id"],
            "target_entity_id": str(other_entity.id),
        },
    )
    assert run_response.status_code == 404


def test_operation_run_duplicate_returns_structured_conflict(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)
    type_response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "review_message",
            "display_name": "Review message",
            "target_entity_type": "church",
            "execution_adapter": "noop",
            "approval_policy": {
                "requires_approval": True,
                "required_role": "editor",
            },
        },
    )
    assert type_response.status_code == 201, type_response.text
    request = {
        "operation_type_id": type_response.json()["id"],
        "target_entity_id": str(entity.id),
        "parameters": {"message": "First draft"},
    }

    first = admin_client.post("/api/ontology/operation-runs", json=request)
    duplicate = admin_client.post("/api/ontology/operation-runs", json=request)

    assert first.status_code == 201, first.text
    assert first.json()["status"] == "pending_approval"
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json() == {
        "detail": {
            "code": "operation_run_already_open",
            "message": "An open run of this operation already exists for the target.",
            "existing_run": {
                "id": first.json()["id"],
                "status": "pending_approval",
            },
        }
    }


def test_ontology_operation_api_rejects_cross_tenant_target(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity(db_session, project)
    wrong_tenant_target = Entity(
        tenant_id=uuid.uuid4(),
        project_id=project.id,
        entity_type="church",
        canonical_name="Wrong Tenant Church",
        properties={},
    )
    db_session.add(wrong_tenant_target)
    db_session.commit()
    db_session.refresh(wrong_tenant_target)

    type_response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "draft_email",
            "display_name": "Draft email",
            "target_entity_type": "church",
            "execution_adapter": "noop",
        },
    )
    assert type_response.status_code == 201, type_response.text

    run_response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": type_response.json()["id"],
            "target_entity_id": str(wrong_tenant_target.id),
        },
    )
    assert run_response.status_code == 404
    assert run_response.json()["detail"] == "operation target not found"


def test_entity_type_contract_embeds_operation_definitions(
    admin_client: TestClient,
    project: Project,
) -> None:
    created_type = admin_client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "church",
            "display_name": "Church",
            "stratum": "operational",
            "operational_config": {
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "drafted", "display_name": "Drafted"},
                ],
            },
        },
    )
    assert created_type.status_code == 201, created_type.text

    operation_type = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "draft_email",
            "display_name": "Draft email",
            "target_entity_type": "church",
            "allowed_source_states": ["new"],
            "resulting_state": "drafted",
            "execution_adapter": "noop",
        },
    )
    assert operation_type.status_code == 201, operation_type.text

    contract = admin_client.get(f"/api/admin/entity-types?project_id={project.id}")
    assert contract.status_code == 200, contract.text
    church = next(item for item in contract.json() if item["name"] == "church")
    assert church["operational_config"]["enabled"] is True
    assert [operation["name"] for operation in church["operation_types"]] == ["draft_email"]


def test_operation_type_must_reference_declared_entity_type_states(
    admin_client: TestClient,
    project: Project,
) -> None:
    created_type = admin_client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "church",
            "display_name": "Church",
            "stratum": "operational",
            "operational_config": {
                "enabled": True,
                "initial_state": "new",
                "states": [{"name": "new", "display_name": "New"}],
            },
        },
    )
    assert created_type.status_code == 201, created_type.text

    operation_type = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "draft_email",
            "display_name": "Draft email",
            "target_entity_type": "church",
            "allowed_source_states": ["qualified"],
            "execution_adapter": "noop",
        },
    )
    assert operation_type.status_code == 422
    assert "declared operational states" in operation_type.text


def test_operation_type_can_be_updated_without_renaming(
    admin_client: TestClient,
    project: Project,
) -> None:
    created_type = admin_client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "order",
            "display_name": "Order",
            "stratum": "operational",
            "operational_config": {
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "paid", "display_name": "Paid"},
                    {"name": "cancelled", "display_name": "Cancelled"},
                ],
            },
        },
    )
    assert created_type.status_code == 201, created_type.text

    created_operation = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "cancel_order",
            "display_name": "Cancel order",
            "target_entity_type": "order",
            "allowed_source_states": ["new"],
            "resulting_state": "cancelled",
            "approval_policy": {"requires_approval": True},
            "execution_adapter": "noop",
        },
    )
    assert created_operation.status_code == 201, created_operation.text
    operation = created_operation.json()

    updated_operation = admin_client.patch(
        f"/api/ontology/operation-types/{operation['id']}",
        json={
            "display_name": "Cancel print order",
            "description": "Close an order with a cancellation note.",
            "target_entity_type": "order",
            "parameter_schema": {"type": "object"},
            "allowed_source_states": ["new", "paid"],
            "resulting_state": "cancelled",
            "approval_policy": {
                "requires_approval": True,
                "allow_auto_execute": False,
            },
            "side_effect_kind": "none",
            "execution_adapter": "noop",
            "adapter_config": {},
            "effect_schema": {
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {"cancelled_by": {"parameter": "actor"}},
                    }
                ],
            },
        },
    )
    assert updated_operation.status_code == 200, updated_operation.text
    body = updated_operation.json()
    assert body["name"] == "cancel_order"
    assert body["display_name"] == "Cancel print order"
    assert body["allowed_source_states"] == ["new", "paid"]
    assert body["effect_schema"]["effects"][0]["properties"]["cancelled_by"] == {
        "parameter": "actor"
    }

    retarget_update = admin_client.patch(
        f"/api/ontology/operation-types/{operation['id']}",
        json={
            "display_name": "Retarget cancel order",
            "target_entity_type": "church",
            "parameter_schema": {"type": "object"},
            "allowed_source_states": ["new"],
            "resulting_state": "cancelled",
            "approval_policy": {},
            "side_effect_kind": "none",
            "execution_adapter": "noop",
            "adapter_config": {},
            "effect_schema": {},
        },
    )
    assert retarget_update.status_code == 422
    assert "ontology migration" in retarget_update.text

    invalid_update = admin_client.patch(
        f"/api/ontology/operation-types/{operation['id']}",
        json={
            "display_name": "Bad cancel order",
            "target_entity_type": "order",
            "parameter_schema": {"type": "object"},
            "allowed_source_states": ["missing"],
            "resulting_state": "cancelled",
            "approval_policy": {},
            "side_effect_kind": "none",
            "execution_adapter": "noop",
            "adapter_config": {},
            "effect_schema": {},
        },
    )
    assert invalid_update.status_code == 422
    assert "declared operational states" in invalid_update.text
