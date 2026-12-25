"""A caller that leaves mid-request never strands an operation run in ``approved``.

The gateway cancels a request's database work when its caller disconnects. An
operation run created with ``execute=true`` used to be committed as
``approved`` before it executed, so a cancellation partway through execution
left it approved with no executor, and every later run on the target was
refused with "An open run of this operation already exists for the target."

A proposal that executes is now one shielded transaction. The live request
scope is cancelled exactly as the gateway does when its caller disconnects.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.api.ontology import operations_mutate
from backend.core.db.statement_budget import (
    RequestDbScope,
    StatementBudgetExceeded,
    detached_from_caller,
    failure_record_budget,
    request_db_scope,
    statement_budget,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type, run_execution
from backend.tests.api.ontology.test_ontology_operations import _seed_entity

pytestmark = pytest.mark.integration


def _auto_executing_proposal(db_session: Session, project: Project, admin_user) -> dict:
    entity = _seed_entity(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="mark_reviewed",
        display_name="Mark reviewed",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "required_role": "editor",
            "allow_auto_execute": True,
        },
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    db_session.commit()
    return {
        "operation_type_id": str(operation_type.id),
        "target_entity_id": str(entity.id),
        "parameters": {},
        "execute": True,
    }


def _propose_inside_request(
    monkeypatch, *, caller_left: bool, shielded: bool
) -> list[RequestDbScope]:
    """Run the create route inside a gateway request scope.

    The test app is not bounded by the gateway, so the scope is opened where the
    route enters its caller-departure shield, which is where the gateway's scope
    already stands. ``caller_left`` cancels it before any work, as a disconnect
    right after the request arrives does; ``shielded=False`` drops the shield, as
    when a spent deadline rather than a disconnect stops the work. Returns the
    scopes opened, so a test can cancel one mid-execution.
    """

    scopes: list[RequestDbScope] = []

    @contextmanager
    def gateway_scope() -> Iterator[None]:
        with request_db_scope(statement_ms=5_000, total_seconds=5) as scope:
            scopes.append(scope)
            if caller_left:
                scope.cancel()
            if shielded:
                with detached_from_caller():
                    yield
            else:
                yield

    monkeypatch.setattr(operations_mutate, "detached_from_caller", gateway_scope)
    return scopes


def _runs_on_target(db_session: Session, target_entity_id: str) -> list[OntologyOperationRun]:
    db_session.expire_all()
    statement = select(OntologyOperationRun).where(
        col(OntologyOperationRun.target_entity_id) == uuid.UUID(target_entity_id)
    )
    return list(db_session.exec(statement).all())


def test_proposal_and_execution_finish_when_the_caller_leaves(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    body = _auto_executing_proposal(db_session, project, admin_user)
    _propose_inside_request(monkeypatch, caller_left=True, shielded=True)

    response = admin_client.post(f"/api/ontology/operation-runs?project_id={project.id}", json=body)

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "succeeded"
    [run] = _runs_on_target(db_session, body["target_entity_id"])
    assert run.status == "succeeded"


def test_a_failure_the_departed_caller_caused_is_recorded_not_stranded(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    """Without the execute shield, the failure record itself must still land."""

    body = _auto_executing_proposal(db_session, project, admin_user)
    # Nothing shields execution, as when a spent deadline rather than a
    # disconnect stops the work: the failure must still be recorded.
    scopes = _propose_inside_request(monkeypatch, caller_left=False, shielded=False)

    def refused(*_args, **_kwargs):
        # The caller leaves mid-execution: the gateway cancels the request, and
        # the statement in flight is refused.
        scopes[-1].cancel()
        raise StatementBudgetExceeded("the request's caller has gone")

    real_adapter = run_execution.execute_adapter
    monkeypatch.setattr(run_execution, "execute_adapter", refused)
    response = admin_client.post(f"/api/ontology/operation-runs?project_id={project.id}", json=body)
    assert response.status_code == 500, response.text
    [run] = _runs_on_target(db_session, body["target_entity_id"])
    assert run.status == "failed"

    # The target is free again: the same proposal goes through.
    monkeypatch.setattr(run_execution, "execute_adapter", real_adapter)
    retry = admin_client.post(f"/api/ontology/operation-runs?project_id={project.id}", json=body)
    assert retry.status_code == 201, retry.text
    assert retry.json()["status"] == "succeeded"


def test_detached_work_keeps_the_request_cap_but_ignores_the_disconnect(engine) -> None:
    with request_db_scope(statement_ms=700, total_seconds=5) as scope:
        scope.cancel()
        with Session(engine) as session:
            with pytest.raises(StatementBudgetExceeded):
                session.execute(text("SELECT 1"))
        with detached_from_caller(), Session(engine) as session:
            assert session.scalar(text("SELECT 1")) == 1
            assert session.scalar(text("SHOW statement_timeout")) == "700ms"


def test_the_failure_record_budget_replaces_a_spent_one_and_restamps_upward(engine) -> None:
    with statement_budget(statement_ms=200, total_seconds=5), Session(engine) as session:
        assert session.scalar(text("SHOW statement_timeout")) == "200ms"
        with failure_record_budget():
            assert session.scalar(text("SHOW statement_timeout")) == "5s"
