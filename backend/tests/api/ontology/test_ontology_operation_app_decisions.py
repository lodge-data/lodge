"""Review decisions made from an App Workspace.

Apps approve, reject, and request revisions through the same single-run routes
as Lodge's approvals queue. The host names the app on those calls; the name is
recorded on the decision's audit event and changes nothing about who may decide.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.permissions.members import add_member

pytestmark = pytest.mark.integration

APP_HEADER = "X-Lodge-App-Workspace-Id"


def _pending_run(
    session: Session, project: Project, actor: User, *, required_role: str, name: str
) -> OntologyOperationRun:
    seeded = session.exec(
        select(EntityTypeDefinition).where(
            EntityTypeDefinition.project_id == project.id,
            EntityTypeDefinition.name == "berth",
        )
    ).first()
    if seeded is None:
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="berth",
                display_name="Berth",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "open",
                    "states": [{"name": "open", "display_name": "Open"}],
                },
            )
        )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="berth",
        canonical_name="Berth 4",
        properties={},
    )
    session.add(target)
    session.flush()
    operation_type = create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name.replace("_", " ").title(),
        target_entity_type="berth",
        approval_policy={"requires_approval": True, "required_role": required_role},
        execution_adapter="noop",
        actor_id=actor.id,
    )
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        actor_id=actor.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    assert run.status == "pending_approval"
    return run


def _events(session: Session, run: OntologyOperationRun, kind: str) -> list[OntologyOperationEvent]:
    session.expire_all()
    return list(
        session.exec(
            select(OntologyOperationEvent).where(
                OntologyOperationEvent.operation_run_id == run.id,
                OntologyOperationEvent.kind == kind,
            )
        ).all()
    )


def test_app_approval_is_recorded_with_the_workspace(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run = _pending_run(db_session, project, admin_user, required_role="editor", name="assign")
    workspace_id = uuid.uuid4()

    response = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/approve?project_id={project.id}",
        headers={APP_HEADER: str(workspace_id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    [approved] = _events(db_session, run, "approved")
    assert approved.payload == {"app_workspace_id": str(workspace_id)}
    assert approved.actor_user_id == admin_user.id
    # The app reads the same trail through the events route, pinned to its project.
    trail = admin_client.get(
        f"/api/ontology/operation-runs/{run.id}/events?project_id={project.id}"
    )
    assert trail.status_code == 200, trail.text
    assert any(
        event["kind"] == "approved"
        and event["payload"].get("app_workspace_id") == str(workspace_id)
        for event in trail.json()
    )
    assert (
        admin_client.get(
            f"/api/ontology/operation-runs/{run.id}/events?project_id={uuid.uuid4()}"
        ).status_code
        == 404
    )


def test_app_rejection_is_recorded_and_a_plain_decision_is_unattributed(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run = _pending_run(db_session, project, admin_user, required_role="editor", name="assign")
    workspace_id = uuid.uuid4()

    response = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/cancel?project_id={project.id}",
        headers={APP_HEADER: str(workspace_id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
    [cancelled] = _events(db_session, run, "cancelled")
    assert cancelled.payload == {"app_workspace_id": str(workspace_id)}

    other = _pending_run(db_session, project, admin_user, required_role="editor", name="other")
    assert admin_client.post(f"/api/ontology/operation-runs/{other.id}/approve").status_code == 200
    [plain] = _events(db_session, other, "approved")
    assert plain.payload == {}


def test_app_approval_still_enforces_the_required_role(
    client: TestClient, db_session: Session, project: Project, admin_user: User, normal_user: User
) -> None:
    client.headers["X-Tenant-Id"] = str(project.tenant_id)
    import backend.core.auth.tokens as tokens

    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    run = _pending_run(db_session, project, admin_user, required_role="admin", name="release")
    token = tokens.issue_token_pair(normal_user).access_token

    response = client.post(
        f"/api/ontology/operation-runs/{run.id}/approve?project_id={project.id}",
        headers={"Authorization": f"Bearer {token}", APP_HEADER: str(uuid.uuid4())},
    )

    # The editor holds operation.run.approve but not the operation's required
    # role; naming an app workspace grants nothing.
    assert response.status_code == 403, response.text
    assert "requires admin role" in response.text
    db_session.expire_all()
    assert db_session.get(OntologyOperationRun, run.id).status == "pending_approval"
    assert _events(db_session, run, "approved") == []


def test_a_malformed_app_workspace_header_is_refused(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    run = _pending_run(db_session, project, admin_user, required_role="editor", name="assign")

    response = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/approve",
        headers={APP_HEADER: "not-a-uuid"},
    )

    assert response.status_code == 422
    db_session.expire_all()
    assert db_session.get(OntologyOperationRun, run.id).status == "pending_approval"
