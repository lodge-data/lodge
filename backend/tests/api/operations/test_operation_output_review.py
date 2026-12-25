"""Review of what an operation's agent reported, before anything is written.

``approval_policy.review_agent_output: true`` on an ``agent_task`` operation
stops the worker after the agent reports: the run waits in
``pending_output_review`` with the reported values on its parameters, and the
same reviewer machinery as a proposal's approval decides it. These tests drive
the REST routes the approvals queue, the App Workspace SDK and the bulk review
use, plus the worker path that parks the run.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session, col, select

from backend.core.auth.tokens import issue_token_pair
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import (
    OntologyOperationEvent,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.agent_execution import execute_operation_agent_task
from backend.modules.ontology.operations.agent_result import record_agent_operation_result
from backend.modules.ontology.operations.object_state import ensure_object_state
from backend.modules.permissions import role_definitions
from backend.modules.permissions.members import add_member, add_member_with_role_id
from backend.tests.conftest import _create_user
from backend.tests.integration.access.test_operation_runs_access import _as

pytestmark = pytest.mark.integration

RUNS = "/api/ontology/operation-runs"

_PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "vendor_name": {"type": "string"},
        "total": {"type": "number"},
    },
}
_EFFECTS: dict[str, Any] = {
    "version": 1,
    "effects": [
        {
            "kind": "update_target_properties",
            "properties": {
                "vendor_name": {"parameter": "vendor_name"},
                "total": {"parameter": "total"},
            },
        }
    ],
}
_REPORT = {"vendor_name": "Harbor Hardware", "total": 184.72}


@pytest.fixture
def world(db_session: Session, project: Project, monkeypatch) -> dict[str, Any]:
    """A receipt type with a revision state, a proposer, a launcher, a reviewer
    (all built-in editors, so all hold operation.run.approve), and an owner
    holding a custom ``receipt_owner`` role."""
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="receipt",
            display_name="Receipt",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "received",
                "states": [
                    {"name": "received", "display_name": "Received"},
                    {"name": "read", "display_name": "Read"},
                    {"name": "needs_revision", "display_name": "Needs revision"},
                ],
            },
        )
    )
    people = {
        name: _create_user(db_session, email=f"{name}@test.local")
        for name in ("proposer", "launcher", "reviewer", "owner")
    }
    for person in people.values():
        person.tenant_id = project.tenant_id
        db_session.add(person)
    for name in ("proposer", "launcher", "reviewer"):
        add_member(db_session, project_id=project.id, user_id=people[name].id, role="editor")
    owner_role = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key="receipt_owner",
        name="Receipt owner",
        capabilities=sorted(BUILTIN_ROLE_CAPABILITIES["editor"]),
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    add_member_with_role_id(
        db_session, project_id=project.id, user_id=people["owner"].id, role_id=owner_role.id
    )
    # An editor who may propose and edit proposals but not approve, and a
    # reviewer who may approve but not execute.
    editor_caps = set(BUILTIN_ROLE_CAPABILITIES["editor"])
    for name, missing in (
        ("limited", "operation.run.approve"),
        ("no_execute", "operation.run.execute"),
    ):
        people[name] = _create_user(db_session, email=f"{name}@test.local")
        people[name].tenant_id = project.tenant_id
        db_session.add(people[name])
        role = role_definitions.create_role(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            scope="project",
            key=f"receipt_{name}",
            name=f"Receipt {name}",
            capabilities=sorted(editor_caps - {missing}),
            actor_capabilities=KNOWN_CAPABILITIES,
        )
        add_member_with_role_id(
            db_session, project_id=project.id, user_id=people[name].id, role_id=role.id
        )
    db_session.commit()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    return people


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}


def _operation(
    db_session: Session,
    project: Project,
    admin_user: User,
    *,
    name: str = "read_receipt",
    **policy: Any,
) -> OntologyOperationTypeDefinition:
    operation = create_operation_type(
        db_session,
        project=project,
        name=name,
        display_name=name.replace("_", " ").title(),
        target_entity_type="receipt",
        parameter_schema=_PARAMETERS,
        resulting_state="read",
        approval_policy={"requires_approval": False, "allow_auto_execute": True, **policy},
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(uuid.uuid4())},
        effect_schema=_EFFECTS,
        actor_id=admin_user.id,
    )
    db_session.commit()
    return operation


def _agent_reports(monkeypatch, values: dict[str, Any]) -> None:
    """Stand in for the agent, which reports through the tool in its own session."""

    def fake_invoke(session, *, run, operation_type, sink):
        record_agent_operation_result(
            session, run=run, operation_type=operation_type, values=values
        )
        return {"final_text": "done", "events": []}

    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        fake_invoke,
    )


def _version(client: TestClient, user: User, project: Project, run_id: uuid.UUID) -> str | None:
    """The run's review_version exactly as this user's list read returns it."""
    listed = client.get(RUNS, params={"project_id": str(project.id)}, headers=_auth(user)).json()
    [read] = [run for run in listed if run["id"] == str(run_id)]
    return read["review_version"]


def _approve(
    client: TestClient,
    user: User,
    project: Project,
    run_id: uuid.UUID,
    *,
    version: str | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    """Approve as a reviewer does: naming the version of the values they read."""
    return client.post(
        f"{RUNS}/{run_id}/approve",
        headers={**_auth(user), **(headers or {})},
        json={"expected_version": version or _version(client, user, project, run_id)},
    )


def _launch(
    db_session: Session,
    project: Project,
    operation: OntologyOperationTypeDefinition,
    *,
    proposer: User,
    launcher: User,
    monkeypatch,
    report: dict[str, Any] | None = None,
) -> tuple[OntologyOperationRun, Entity]:
    """Propose and launch the agent, and let it report. Returns the parked run."""
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="receipt",
        canonical_name=f"Receipt {uuid.uuid4().hex[:6]}",
        properties={"vendor_name": "Unknown"},
    )
    db_session.add(target)
    db_session.flush()
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=proposer.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=launcher.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()
    _agent_reports(monkeypatch, _REPORT if report is None else report)
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)
    db_session.refresh(target)
    return run, target


def _reload(db_session: Session, model: Any, row_id: uuid.UUID) -> Any:
    db_session.expire_all()
    return db_session.get(model, row_id)


def _events(db_session: Session, run_id: uuid.UUID, kind: str) -> list[OntologyOperationEvent]:
    db_session.expire_all()
    return list(
        db_session.exec(
            select(OntologyOperationEvent).where(
                OntologyOperationEvent.operation_run_id == run_id,
                OntologyOperationEvent.kind == kind,
            )
        ).all()
    )


def _outcomes(db_session: Session, run_id: uuid.UUID) -> list[str]:
    db_session.expire_all()
    rows = db_session.exec(
        select(DomainEvent).where(col(DomainEvent.verb).like("ontology.operation.%"))
    ).all()
    return sorted(
        row.verb
        for row in rows
        if (row.payload or {}).get("operation_run_id") == str(run_id)
        and row.verb != "ontology.operation.approval_requested"
    )


def test_agent_output_is_held_for_review(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    assert run.status == "pending_output_review"
    assert run.parameters == _REPORT
    # Nothing reached the ontology: no property, no state move, no outcome.
    assert target.properties == {"vendor_name": "Unknown"}
    state = ensure_object_state(db_session, target, actor_kind="operation", actor_id=None)
    assert state.state == "received"
    assert _outcomes(db_session, run.id) == []
    [requested] = [
        e for e in _events(db_session, run.id, "approval_requested") if e.payload.get("review")
    ]
    assert requested.payload == {
        "review": "agent_output",
        "reported_parameters": ["total", "vendor_name"],
    }
    # Every approver is told, the proposer included: nobody is in the room when
    # an agent finishes.
    db_session.expire_all()
    notified = {
        row.user_id
        for row in db_session.exec(
            select(Notification).where(Notification.verb == "ontology.operation.approval_requested")
        ).all()
        if (row.payload or {}).get("operation_run_id") == str(run.id)
        and (row.payload or {}).get("review") == "agent_output"
    }
    assert {world["proposer"].id, world["launcher"].id, world["reviewer"].id} <= notified

    count = client.get(
        f"{RUNS}/pending-count",
        params={"project_id": str(project.id)},
        headers=_auth(world["reviewer"]),
    )
    assert count.status_code == 200, count.text
    assert count.json()["count"] == 1
    queue = client.get(
        RUNS,
        params={"project_id": str(project.id), "status": "pending_approval,pending_output_review"},
        headers=_auth(world["reviewer"]),
    )
    assert queue.status_code == 200, queue.text
    [listed] = queue.json()
    assert listed["id"] == str(run.id)
    assert listed["status"] == "pending_output_review"
    assert listed["parameters"] == _REPORT
    assert listed["can_approve"] is True
    # A held run is decided, not executed.
    executed = client.post(f"{RUNS}/{run.id}/execute", headers=_auth(world["reviewer"]))
    assert executed.status_code == 409, executed.text


def test_approving_applies_the_effects_once_and_announces_success(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    approved = _approve(client, world["reviewer"], project, run.id)

    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "succeeded"
    assert body["output_reviewed_by"] == str(world["reviewer"].id)
    assert body["output_reviewed_by_display_name"] == "reviewer"
    target = _reload(db_session, Entity, target.id)
    assert target.properties["vendor_name"] == "Harbor Hardware"
    assert target.properties["total"] == 184.72
    state = ensure_object_state(db_session, target, actor_kind="operation", actor_id=None)
    assert state.state == "read"
    assert _outcomes(db_session, run.id) == ["ontology.operation.succeeded"]
    [approval] = _events(db_session, run.id, "approved")
    assert approval.actor_user_id == world["reviewer"].id
    assert approval.payload == {"review": "agent_output"}
    assert len(_events(db_session, run.id, "succeeded")) == 1

    again = _approve(client, world["reviewer"], project, run.id)
    assert again.status_code == 409, again.text
    assert _outcomes(db_session, run.id) == ["ontology.operation.succeeded"]
    assert len(_events(db_session, run.id, "succeeded")) == 1


def test_rejecting_writes_nothing(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    rejected = client.post(f"{RUNS}/{run.id}/cancel", headers=_auth(world["reviewer"]))

    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "cancelled"
    assert rejected.json()["output_reviewed_by_display_name"] == "reviewer"
    target = _reload(db_session, Entity, target.id)
    assert target.properties == {"vendor_name": "Unknown"}
    state = ensure_object_state(db_session, target, actor_kind="operation", actor_id=None)
    assert state.state == "received"
    assert _outcomes(db_session, run.id) == ["ontology.operation.cancelled"]


def test_the_launcher_and_proposer_cannot_approve_without_self_approval(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(
        db_session, project, admin_user, review_agent_output=True, allow_self_approval=False
    )
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    listed = client.get(
        RUNS, params={"project_id": str(project.id)}, headers=_auth(world["launcher"])
    ).json()
    assert [r["can_approve"] for r in listed if r["id"] == str(run.id)] == [False]
    by_launcher = _approve(client, world["launcher"], project, run.id)
    assert by_launcher.status_code == 403, by_launcher.text
    assert "launched the agent" in by_launcher.json()["detail"]
    by_proposer = _approve(client, world["proposer"], project, run.id)
    assert by_proposer.status_code == 403, by_proposer.text
    assert _reload(db_session, OntologyOperationRun, run.id).status == "pending_output_review"
    assert _reload(db_session, Entity, target.id).properties == {"vendor_name": "Unknown"}

    approved = _approve(client, world["reviewer"], project, run.id)
    assert approved.status_code == 200, approved.text
    assert _events(db_session, run.id, "approved")[0].payload == {
        "allow_self_approval": False,
        "review": "agent_output",
    }


def test_approver_roles_decide_agent_output(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(
        db_session,
        project,
        admin_user,
        review_agent_output=True,
        approver_roles=["receipt_owner"],
    )
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    for action in ("approve", "cancel"):
        refused = client.post(f"{RUNS}/{run.id}/{action}", headers=_auth(world["reviewer"]))
        assert refused.status_code == 403, refused.text
        assert "Receipt owner" in refused.json()["detail"]
    bulk = client.post(
        f"{RUNS}/bulk-review",
        headers=_auth(world["reviewer"]),
        json={
            "project_id": str(project.id),
            "run_ids": [str(run.id)],
            "action": "approve_execute",
            "expected_versions": {
                str(run.id): _version(client, world["reviewer"], project, run.id)
            },
        },
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["results"][0]["ok"] is False
    assert _reload(db_session, Entity, target.id).properties == {"vendor_name": "Unknown"}

    approved = _approve(client, world["owner"], project, run.id)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "succeeded"
    assert _events(db_session, run.id, "approved")[0].payload["matched_role"] == "receipt_owner"


def test_a_reviewer_corrects_the_reported_values_before_approving(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    invalid = client.patch(
        f"{RUNS}/{run.id}/parameters",
        headers=_auth(world["reviewer"]),
        json={"parameters": {"total": "a lot"}},
    )
    assert invalid.status_code == 409, invalid.text
    assert "is not of type 'number'" in invalid.json()["detail"]
    edited = client.patch(
        f"{RUNS}/{run.id}/parameters",
        headers=_auth(world["reviewer"]),
        json={"parameters": {"total": 18.47}},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "pending_output_review"
    assert edited.json()["parameters"]["total"] == 18.47
    [edit] = _events(db_session, run.id, "edited")
    assert edit.payload == {"target": "parameters", "changed": ["total"]}

    approved = _approve(client, world["reviewer"], project, run.id)
    assert approved.status_code == 200, approved.text
    target = _reload(db_session, Entity, target.id)
    assert target.properties["total"] == 18.47
    assert target.properties["vendor_name"] == "Harbor Hardware"

    # A decided run is no longer editable.
    late = client.patch(
        f"{RUNS}/{run.id}/parameters",
        headers=_auth(world["reviewer"]),
        json={"parameters": {"total": 1}},
    )
    assert late.status_code == 409, late.text


def test_request_revision_sends_the_target_back_without_writing(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(
        db_session,
        project,
        admin_user,
        review_agent_output=True,
        review_decisions=["approve", "reject", "request_revision"],
    )
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    revised = client.post(f"{RUNS}/{run.id}/request-revision", headers=_auth(world["reviewer"]))

    assert revised.status_code == 200, revised.text
    assert revised.json()["status"] == "cancelled"
    target = _reload(db_session, Entity, target.id)
    assert target.properties == {"vendor_name": "Unknown"}
    state = ensure_object_state(db_session, target, actor_kind="operation", actor_id=None)
    assert state.state == "needs_revision"


def test_bulk_approve_applies_held_output_without_a_second_execute(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    bulk = client.post(
        f"{RUNS}/bulk-review",
        headers=_auth(world["reviewer"]),
        json={
            "project_id": str(project.id),
            "run_ids": [str(run.id)],
            "action": "approve_execute",
            "expected_versions": {
                str(run.id): _version(client, world["reviewer"], project, run.id)
            },
        },
    )

    assert bulk.status_code == 200, bulk.text
    [result] = bulk.json()["results"]
    assert result["ok"] is True, result
    assert result["status"] == "succeeded"
    assert _reload(db_session, Entity, target.id).properties["vendor_name"] == "Harbor Hardware"
    assert _outcomes(db_session, run.id) == ["ontology.operation.succeeded"]


def test_run_reads_name_the_approver_in_one_user_query(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    from backend.api.ontology.operations_context import _run_reads_with_context

    # A proposal approved before it ran, then its output approved by someone else.
    operation = _operation(
        db_session,
        project,
        admin_user,
        review_agent_output=True,
        requires_approval=True,
        allow_auto_execute=False,
    )
    runs = []
    for _ in range(3):
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="receipt",
            canonical_name=f"Receipt {uuid.uuid4().hex[:6]}",
            properties={},
        )
        db_session.add(target)
        db_session.commit()
        created = client.post(
            RUNS,
            headers=_auth(world["proposer"]),
            json={"operation_type_id": str(operation.id), "target_entity_id": str(target.id)},
        )
        assert created.status_code == 201, created.text
        run_id = created.json()["id"]
        assert (
            client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["owner"])).status_code
            == 200
        )
        launched = client.post(f"{RUNS}/{run_id}/execute", headers=_auth(world["launcher"]))
        assert launched.status_code == 200, launched.text
        _agent_reports(monkeypatch, _REPORT)
        execute_operation_agent_task(db_session, run_id=uuid.UUID(run_id))
        db_session.commit()
        decided = _approve(client, world["reviewer"], project, uuid.UUID(run_id))
        assert decided.status_code == 200, decided.text
        runs.append(run_id)

    listed = client.get(
        RUNS, params={"project_id": str(project.id)}, headers=_auth(world["reviewer"])
    ).json()
    for read in (r for r in listed if r["id"] in runs):
        assert read["status"] == "succeeded"
        assert read["proposed_by_display_name"] == "proposer"
        assert read["approved_by"] == str(world["owner"].id)
        assert read["approved_by_display_name"] == "owner"
        assert read["output_reviewed_by_display_name"] == "reviewer"

    db_session.expire_all()
    rows = list(
        db_session.exec(
            select(OntologyOperationRun).where(
                col(OntologyOperationRun.id).in_([uuid.UUID(r) for r in runs])
            )
        ).all()
    )
    user_selects: list[str] = []

    def count_user_reads(_conn, _cursor, statement, *_args):
        if "FROM users" in statement:
            user_selects.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", count_user_reads)
    try:
        reads = _run_reads_with_context(
            db_session,
            rows,
            caller_capabilities=frozenset(BUILTIN_ROLE_CAPABILITIES["editor"]),
        )
    finally:
        event.remove(connection, "before_cursor_execute", count_user_reads)
    assert {read.approved_by_display_name for read in reads} == {"owner"}
    assert len(user_selects) == 1, user_selects


def test_without_the_option_the_agent_output_applies_at_once(
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user)
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )

    assert run.status == "succeeded"
    assert run.output_reviewed_by is None
    assert target.properties["vendor_name"] == "Harbor Hardware"
    assert _outcomes(db_session, run.id) == ["ontology.operation.succeeded"]
    assert not [
        e for e in _events(db_session, run.id, "approval_requested") if e.payload.get("review")
    ]


def test_an_agent_that_reported_nothing_is_failed_not_held(
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="receipt",
        canonical_name="Receipt silent",
        properties={},
    )
    db_session.add(target)
    db_session.flush()
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=world["proposer"].id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=world["launcher"].id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        lambda session, **_kwargs: {"final_text": "nothing", "events": []},
    )

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()

    run = _reload(db_session, OntologyOperationRun, run.id)
    assert run.status == "failed"
    assert "report_operation_result" in (run.error or "")


def test_the_worker_finishes_its_execution_when_output_is_held(
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
) -> None:
    from backend.core.runtime import Claimed
    from backend.modules.ontology.operations.execution_worker import (
        claim_operation_execution,
        execute_claimed_operation,
    )
    from backend.workers import ontology_operations as worker

    monkeypatch.undo()
    monkeypatch.setattr(worker.run_ontology_operation_execution, "send", lambda *_a, **_k: None)
    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="receipt",
        canonical_name="Receipt via worker",
        properties={},
    )
    db_session.add(target)
    db_session.flush()
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=world["proposer"].id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=world["launcher"].id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    _agent_reports(monkeypatch, _REPORT)

    execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.refresh(run)
    db_session.refresh(execution)

    assert run.status == "pending_output_review"
    assert execution.status == "succeeded"
    assert _reload(db_session, Entity, target.id).properties == {}


def test_the_option_is_validated(
    db_session: Session, project: Project, admin_user: User, world
) -> None:
    from backend.modules.ontology.operations.errors import OperationValidationError

    with pytest.raises(OperationValidationError, match="must be a boolean"):
        _operation(db_session, project, admin_user, review_agent_output="yes")
    db_session.rollback()
    with pytest.raises(OperationValidationError, match="only to agent_task"):
        create_operation_type(
            db_session,
            project=project,
            name="plain_update",
            display_name="Plain update",
            target_entity_type="receipt",
            approval_policy={"review_agent_output": True},
            execution_adapter="noop",
            actor_id=admin_user.id,
        )


def test_the_agent_control_tool_cannot_approve_agent_output(
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    monkeypatch,
    session_factory,
) -> None:
    from backend.core.agent.ontology_operation_control_tool import (
        ControlOntologyOperationTool,
    )
    from backend.tests.unit.agent.test_ontology_operation_agent_tools import (
        _context,
        _conversation,
    )

    operation = _operation(db_session, project, admin_user, review_agent_output=True)
    run, target = _launch(
        db_session,
        project,
        operation,
        proposer=world["proposer"],
        launcher=world["launcher"],
        monkeypatch=monkeypatch,
    )
    tool = ControlOntologyOperationTool(session_factory, project.id, user_id=world["reviewer"].id)
    conversation = _conversation(db_session, project, world["reviewer"])
    tool.set_invocation_context(_context(conversation, tool.name(), world["reviewer"]))

    with _as(project, world["reviewer"]):
        refused = tool._execute_sync({"operation_run_id": str(run.id), "action": "approve"})

    assert refused["ok"] is False
    assert "human review" in refused["error"]
    assert _reload(db_session, OntologyOperationRun, run.id).status == "pending_output_review"
    assert _reload(db_session, Entity, target.id).properties == {"vendor_name": "Unknown"}
