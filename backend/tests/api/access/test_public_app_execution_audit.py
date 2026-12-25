"""Public execution records its actual actor and host on the execution event."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import select

from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
)
from backend.modules.ontology.operations import create_operation_type
from backend.tests.api.operations.test_public_app_operational_runtime import _task
from backend.tests.api.operations.test_public_app_operations import (
    app_actor as app_actor,
)
from backend.tests.api.operations.test_public_app_operations import (
    operational_project as operational_project,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("native_proposal", [True, False], ids=["native-approved", "inline-public"])
def test_public_execution_records_host_and_actual_executor(
    publisher, visitor, db_session, operational_project, admin_user, app_actor, native_proposal
):
    workspace, link, user, headers = app_actor
    target = _task(db_session, operational_project)
    operation = create_operation_type(
        db_session,
        project=operational_project,
        name="audited_execution",
        display_name="Audited execution",
        target_entity_type="review_task",
        approval_policy={
            "requires_approval": native_proposal,
            "allow_auto_execute": not native_proposal,
            "required_role": "editor",
        },
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    db_session.commit()
    body = {"operation_type_id": str(operation.id), "target_entity_id": str(target.id)}
    public_path = f"/api/public-apps/{link}/ontology/operation-runs"
    if native_proposal:
        created = publisher.post(
            "/api/ontology/operation-runs",
            params={"project_id": str(operational_project.id)},
            json=body,
        )
        assert created.status_code == 201, created.text
        native_run = created.json()
        assert native_run["project_branch_id"] is None
        assert native_run["proposed_by"] == str(admin_user.id)
        approved = publisher.post(f"/api/ontology/operation-runs/{native_run['id']}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["approved_by"] == str(admin_user.id)
        response = visitor.post(f"{public_path}/{native_run['id']}/execute", headers=headers)
    else:
        response = visitor.post(public_path, json={**body, "execute": True}, headers=headers)
    assert response.status_code == (200 if native_proposal else 201), response.text
    result = response.json()
    assert result["status"] == "succeeded"
    assert result["executed_by"] == str(user.id)
    db_session.expire_all()
    stored = db_session.get(OntologyOperationRun, uuid.UUID(result["id"]))
    assert stored.status == "succeeded" and stored.executed_by == user.id
    events = db_session.exec(
        select(OntologyOperationEvent).where(
            OntologyOperationEvent.operation_run_id == stored.id,
            OntologyOperationEvent.kind == "executing",
        )
    ).all()
    assert len(events) == 1
    assert events[0].actor_user_id == user.id
    assert events[0].payload.get("app_workspace_id") == workspace["id"]
