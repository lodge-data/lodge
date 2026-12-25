"""An operation backed by an agent task: hand off, progress, cancel."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.runtime.recovery import sweep_run_kind
from backend.models.automation import WorkflowAgentTask
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.operation_progress import OperationProgress
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    cancel_operation_run,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.execution_reconciliation import (
    reconcile_operation_executions,
)
from backend.modules.ontology.operations.execution_run_kind import (
    OPERATION_EXECUTION_RUN_KIND,
)

pytestmark = pytest.mark.unit


def _fixture(session: Session, project: Project, admin_user):
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "drafting",
                "states": [{"name": "drafting", "display_name": "Drafting"}],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name="Grace Church",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="draft outreach",
        goal_prompt="Draft an outreach message.",
    )
    session.add(entity)
    session.add(task)
    session.flush()
    operation_type = create_operation_type(
        session,
        project=project,
        name="draft_message",
        display_name="Draft message",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(task.id)},
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.flush()
    return entity, task, operation_type, run


def test_the_adapter_hands_off_rather_than_blocking(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The caller is an HTTP request or a rule sweep; neither can sit for
    minutes while an agent thinks."""
    from backend.modules.ontology.operations import agent_adapter

    entity, task, operation_type, run = _fixture(db_session, project, admin_user)

    result = agent_adapter.enqueue_agent_task_adapter(
        db_session, operation_type=operation_type, run=run, target=entity
    )
    db_session.flush()

    assert result["handed_off"] is True
    assert result["agent_task_id"] == str(task.id)

    # Progress is visible the moment it is dispatched, not whenever a worker
    # happens to pick it up.
    progress = db_session.exec(
        select(OperationProgress).where(OperationProgress.operation_id == run.id)
    ).one()
    assert progress.stage == "queued"


def test_worker_dispatch_waits_for_the_operation_commit(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """A worker cannot load a run until the transaction that created it exists."""
    from backend.workers import ontology_operations as worker

    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    sent: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(
        worker.run_ontology_operation_execution,
        "send_with_options",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    assert run.status == "executing"
    assert sent == []
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    assert execution.status == "queued"
    assert execution.attempt_limit == 1

    db_session.commit()
    assert sent == [
        (
            (),
            {
                "args": (str(execution.id),),
                "kwargs": {"project_branch_id": None},
                "access_principal": None,
            },
        )
    ]


def test_broker_failure_cannot_lose_a_committed_operation(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The low-latency offer may fail; recovery owns the durable retry."""
    from backend.workers import ontology_operations as worker

    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    monkeypatch.setattr(
        worker.run_ontology_operation_execution,
        "send_with_options",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("redis unavailable")),
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()

    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    assert execution.status == "queued"
    execution.created_at = utcnow() - timedelta(minutes=5)
    db_session.add(execution)
    db_session.commit()

    recovered: list[dict] = []
    kind = replace(
        OPERATION_EXECUTION_RUN_KIND,
        dispatch=lambda **kwargs: recovered.append(kwargs),
    )
    monkeypatch.setattr("backend.core.runtime.recovery._pending_offers", lambda *_: set())
    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    assert recovered == [{"run_id": execution.id, "project_branch_id": None}]


def test_cancelling_queued_work_terminalizes_it_without_worker_claim(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    from backend.workers import ontology_operations as worker

    monkeypatch.setattr(
        worker.run_ontology_operation_execution,
        "send_with_options",
        lambda *_args, **_kwargs: None,
    )
    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    cancel_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    assert run.status == "cancelled"
    assert execution.status == "cancelled"
    assert execution.cancel_requested_at is not None


def test_non_replayable_adapter_honors_its_per_execution_attempt_limit(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    from backend.core.runtime import Claimed, Refused, claim_run
    from backend.workers import ontology_operations as worker

    monkeypatch.setattr(
        worker.run_ontology_operation_execution,
        "send_with_options",
        lambda *_args, **_kwargs: None,
    )
    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    first = claim_run(db_session, OPERATION_EXECUTION_RUN_KIND, execution.id)
    assert isinstance(first, Claimed)
    db_session.commit()

    execution = db_session.get(OntologyOperationExecution, execution.id)
    assert execution is not None
    execution.lease_expires_at = utcnow() - timedelta(minutes=10)
    db_session.add(execution)
    db_session.commit()
    second = claim_run(db_session, OPERATION_EXECUTION_RUN_KIND, execution.id)

    assert isinstance(second, Refused)
    assert second.reason == "attempt_cap_exceeded"


def test_reconciliation_does_not_starve_behind_already_mirrored_rows(
    db_session: Session, project: Project, admin_user
) -> None:
    entity, _task, operation_type, old_run = _fixture(db_session, project, admin_user)
    old_run.status = "cancelled"
    db_session.add(old_run)
    db_session.add(
        OntologyOperationExecution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_run_id=old_run.id,
            adapter="agent_task",
            status="cancelled",
            stage="cancelled",
            completed_at=utcnow() - timedelta(minutes=5),
            attempt_limit=1,
        )
    )
    newer_target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity.entity_type,
        canonical_name="Second durable operation target",
    )
    db_session.add(newer_target)
    db_session.flush()
    pending_run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=newer_target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    pending_run.status = "executing"
    pending_run.executed_by = admin_user.id
    db_session.add(pending_run)
    db_session.add(
        OntologyOperationExecution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_run_id=pending_run.id,
            adapter="agent_task",
            status="failed",
            stage="failed",
            error="abandoned after 1 of 1 attempts",
            completed_at=utcnow(),
            attempt_limit=1,
        )
    )
    db_session.commit()

    assert reconcile_operation_executions(db_session, limit=1) == 1
    db_session.refresh(pending_run)
    assert pending_run.status == "failed"
    assert pending_run.error == "abandoned after 1 of 1 attempts"


def test_the_sink_reports_cancellation_the_worker_polls(
    db_session: Session, project: Project, admin_user
) -> None:
    """cancel_operation_run records a request; this is what observes it."""
    from backend.modules.ontology.operations.agent_adapter import OperationRunSink

    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    sink = OperationRunSink(run)
    assert sink.is_cancel_requested() is False

    run.cancel_requested_at = datetime.now(timezone.utc)
    db_session.add(run)
    db_session.flush()
    assert sink.is_cancel_requested() is True

    # It reports to the operation, not to a pipeline node.
    assert sink.run_id == run.id
    assert sink.correlation_id == run.id
    assert str(run.operation_type_id) in sink.node_key


def test_a_cancelled_run_is_not_started_by_the_worker(
    db_session: Session, project: Project, admin_user
) -> None:
    """A cancel that lands between enqueue and pickup must be honoured."""
    from backend.modules.ontology.operations.agent_execution import (
        execute_operation_agent_task,
    )

    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    run.status = "executing"
    run.cancel_requested_at = datetime.now(timezone.utc)
    db_session.add(run)
    db_session.commit()

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.flush()

    db_session.refresh(run)
    assert run.status == "cancelled"

    from backend.models.events.domain_events import DomainEvent

    verbs = {
        event.verb
        for event in db_session.exec(
            select(DomainEvent).where(DomainEvent.asset_id == run.target_entity_id)
        ).all()
    }
    assert "ontology.operation.cancelled" in verbs
    assert "ontology.operation.succeeded" not in verbs


def test_the_worker_ignores_a_run_that_is_no_longer_executing(
    db_session: Session, project: Project, admin_user
) -> None:
    """Approved-then-cancelled, or finished by another attempt. Neither is an
    error, and neither should be re-run for its side effects."""
    from backend.modules.ontology.operations.agent_execution import (
        execute_operation_agent_task,
    )

    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    run.status = "cancelled"
    db_session.add(run)
    db_session.commit()

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.flush()
    db_session.refresh(run)
    assert run.status == "cancelled"
    assert (
        db_session.exec(
            select(OperationProgress).where(OperationProgress.operation_id == run.id)
        ).first()
        is None
    )


def test_a_failure_is_recorded_and_not_retried_blindly(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """An agent task has side effects; a blind retry would re-run them."""
    from backend.modules.ontology.operations import agent_execution

    _entity, _task, _operation_type, run = _fixture(db_session, project, admin_user)
    run.status = "executing"
    db_session.add(run)
    db_session.commit()

    def _boom(*_args, **_kwargs):
        raise RuntimeError("the model refused")

    monkeypatch.setattr(agent_execution, "_run", _boom)
    agent_execution.execute_operation_agent_task(db_session, run_id=run.id)
    db_session.flush()
    db_session.refresh(run)

    assert run.status == "failed"
    assert "the model refused" in (run.error or "")

    from backend.models.events.domain_events import DomainEvent

    failures = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "ontology.operation.failed")
    ).all()
    # The class, not the text: this verb is webhook-visible.
    assert failures
    assert failures[-1].payload.get("error_kind") == "AgentTaskError"
    assert "the model refused" not in str(failures[-1].payload)
