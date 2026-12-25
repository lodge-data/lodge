"""An operation agent run cut short by a deploy is replayed only when it changed nothing.

Extraction runs started, a deploy replaced the
worker under them, and they later failed "abandoned after 1 of 1 attempts"
with zero agent events. Agent-task executions get one attempt because their
agent may change data, but these had not changed anything. The ledger on the
execution records every change the agent is allowed to make before it runs;
an interrupted attempt with an empty ledger goes back to the queue, and any
other fails with a reason that says what happened and what to do.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from dramatiq.middleware import Shutdown
from sqlmodel import Session, select

import backend.core.runtime as lifecycle
import backend.workers.runtime as worker_runtime
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.runtime import FAILURE_ATTEMPT_CAP_EXCEEDED, FAILURE_INTERRUPTED, Claimed
from backend.core.runtime.lease import claim_run
from backend.core.runtime.recovery import sweep_run_kind
from backend.models.automation import WorkflowAgentTask
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.agent_interruption import (
    LEDGER_KEY,
    MAX_AGENT_CLAIMS,
    UNTRACKED_INTERRUPTION,
    agent_change_recorder,
    interrupted_agent_verdict,
)
from backend.modules.ontology.operations.execution_reconciliation import (
    reconcile_operation_executions,
)
from backend.modules.ontology.operations.execution_run_kind import (
    OPERATION_EXECUTION_RUN_KIND,
)
from backend.modules.ontology.operations.execution_worker import (
    claim_operation_execution,
    record_execution_interruption,
)
from backend.workers import ontology_operations as worker

pytestmark = pytest.mark.unit


def _executing_run(
    session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    *,
    review_agent_output: bool = False,
) -> tuple[OntologyOperationRun, OntologyOperationExecution]:
    """An agent-task run handed to the worker: executing, one queued execution."""
    monkeypatch.setattr(
        worker.run_ontology_operation_execution, "send_with_options", lambda *_a, **_k: None
    )
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="vendor",
            display_name="Vendor",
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
        entity_type="vendor",
        canonical_name="VEND-BAE-BRADLEY",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="extract evidence",
        goal_prompt="Extract evidence.",
    )
    session.add(target)
    session.add(task)
    session.flush()
    policy: dict[str, Any] = {"requires_approval": False, "allow_auto_execute": True}
    effects: dict[str, Any] | None = None
    parameters: dict[str, Any] = {"type": "object", "properties": {}}
    if review_agent_output:
        policy["review_agent_output"] = True
        parameters = {"type": "object", "properties": {"summary": {"type": "string"}}}
        effects = {
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"summary": {"parameter": "summary"}},
                }
            ],
        }
    operation_type = create_operation_type(
        session,
        project=project,
        name="extract_evidence",
        display_name="Extract evidence",
        target_entity_type="vendor",
        parameter_schema=parameters,
        approval_policy=policy,
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(task.id)},
        effect_schema=effects,
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    execution = session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    assert (run.status, execution.attempt_limit) == ("executing", 1)
    return run, execution


def _claim(session: Session, execution: OntologyOperationExecution) -> Claimed:
    claim = claim_operation_execution(session, execution_id=execution.id)
    session.commit()
    assert isinstance(claim, Claimed)
    session.refresh(execution)
    return claim


def _kill_worker(session: Session, execution: OntologyOperationExecution) -> None:
    """The worker vanished without a word: SIGKILL past the shutdown grace."""
    execution.lease_expires_at = utcnow() - timedelta(minutes=30)
    session.add(execution)
    session.commit()


def _sweep(session: Session) -> tuple[Any, list[dict[str, Any]]]:
    recovered: list[dict[str, Any]] = []
    kind = replace(OPERATION_EXECUTION_RUN_KIND, dispatch=lambda **kw: recovered.append(kw))
    return sweep_run_kind(session, kind), recovered


def _sessions(session: Session):
    """Separate sessions on the test's connection, as the worker's are on the pool."""
    return lambda: Session(bind=session.get_bind(), join_transaction_mode="create_savepoint")


def _agent_changed(session: Session, run_id: uuid.UUID, tool: str) -> None:
    agent_change_recorder(_sessions(session), operation_run_id=run_id)(tool, "ontology_write")


# The verdict itself, on the row alone.


def _row(adapter: str = "agent_task", **ledger: Any) -> SimpleNamespace:
    checkpoint = {LEDGER_KEY: ledger} if ledger else {}
    return SimpleNamespace(adapter=adapter, checkpoint=checkpoint)


def test_other_adapters_keep_their_attempt_budget() -> None:
    assert interrupted_agent_verdict(_row("model_inference", claims=1, changes={})) is None


def test_an_agent_that_changed_nothing_is_replayed() -> None:
    verdict = interrupted_agent_verdict(_row(claims=1, changes={}))
    assert verdict is not None and verdict.replay


def test_an_agent_that_changed_data_is_never_replayed() -> None:
    verdict = interrupted_agent_verdict(_row(claims=1, changes={"create_entity": 2}))
    assert verdict is not None and not verdict.replay
    assert verdict.error is not None
    assert "2 changes (create_entity x2)" in verdict.error
    assert "propose the operation again" in verdict.error


def test_an_attempt_without_a_ledger_is_not_assumed_safe() -> None:
    verdict = interrupted_agent_verdict(_row())
    assert verdict is not None and not verdict.replay
    assert verdict.error == UNTRACKED_INTERRUPTION


def test_an_agent_interrupted_on_every_claim_stops_being_restarted() -> None:
    verdict = interrupted_agent_verdict(_row(claims=MAX_AGENT_CLAIMS, changes={}))
    assert verdict is not None and not verdict.replay
    assert f"{MAX_AGENT_CLAIMS} times" in (verdict.error or "")
    assert "wrote nothing" in (verdict.error or "")


# The ledger.


def test_a_claim_opens_the_ledger_and_each_claim_counts(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    _claim(db_session, execution)
    assert execution.checkpoint[LEDGER_KEY] == {"claims": 1, "changes": {}}


def test_the_recorder_counts_changes_and_ignores_the_report(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    _claim(db_session, execution)
    record = agent_change_recorder(_sessions(db_session), operation_run_id=run.id)

    record("report_operation_result", "ontology_operation")
    record("create_entity", "ontology_write")
    record("create_entity", "ontology_write")
    record("deliver_file", "asset_write")

    db_session.refresh(execution)
    assert execution.checkpoint[LEDGER_KEY] == {
        "claims": 1,
        "changes": {"create_entity": 2, "deliver_file": 1},
    }


def test_a_change_with_no_execution_to_record_on_is_refused(db_session: Session) -> None:
    record = agent_change_recorder(_sessions(db_session), operation_run_id=uuid.uuid4())
    with pytest.raises(RuntimeError, match="no execution"):
        record("create_entity", "ontology_write")


# Recovery, for a worker killed without the chance to record anything.


def test_a_killed_attempt_whose_agent_never_started_is_redispatched(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The case above: zero agent events, one attempt, killed by a deploy."""
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    _claim(db_session, execution)
    _kill_worker(db_session, execution)

    outcome, recovered = _sweep(db_session)

    assert (outcome.dispatched, outcome.attempt_cap_failures) == (1, 0)
    assert recovered == [{"run_id": execution.id, "project_branch_id": None}]
    db_session.refresh(execution)
    db_session.refresh(run)
    assert (execution.status, execution.attempt_count) == ("queued", 0)
    assert run.status == "executing"
    # The replay is claimable, which is what a spent attempt budget prevented.
    assert isinstance(claim_operation_execution(db_session, execution_id=execution.id), Claimed)
    db_session.commit()
    db_session.refresh(execution)
    assert execution.checkpoint[LEDGER_KEY] == {"claims": 2, "changes": {}}


def test_a_killed_review_attempt_whose_agent_only_reported_is_redispatched(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """A report is staged on the run, applied only after review, and cleared
    by the next attempt, so it is not a change a replay could repeat."""
    run, execution = _executing_run(
        db_session, project, admin_user, monkeypatch, review_agent_output=True
    )
    _claim(db_session, execution)
    _agent_changed(db_session, run.id, "report_operation_result")
    _kill_worker(db_session, execution)

    outcome, recovered = _sweep(db_session)

    assert outcome.dispatched == 1
    db_session.refresh(execution)
    assert execution.status == "queued"


def test_a_killed_attempt_whose_agent_changed_data_fails_with_what_to_do(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    _claim(db_session, execution)
    _agent_changed(db_session, run.id, "create_relationship")
    _kill_worker(db_session, execution)

    outcome, recovered = _sweep(db_session)

    assert (outcome.interrupted_failures, outcome.dispatched) == (1, 0)
    assert recovered == []
    db_session.refresh(execution)
    assert (execution.status, execution.failure_kind) == ("failed", FAILURE_INTERRUPTED)
    assert "create_relationship x1" in (execution.error or "")
    assert "abandoned" not in (execution.error or "")

    # The operator reads the reason on the operation run itself.
    assert reconcile_operation_executions(db_session) == 1
    db_session.refresh(run)
    assert (run.status, run.error) == ("failed", execution.error)


def test_a_killed_attempt_claimed_before_tracking_is_not_replayed(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Claimed by the previous release, which kept no ledger."""
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    assert isinstance(claim_run(db_session, OPERATION_EXECUTION_RUN_KIND, execution.id), Claimed)
    db_session.commit()
    db_session.refresh(execution)
    _kill_worker(db_session, execution)

    outcome, recovered = _sweep(db_session)

    assert (outcome.interrupted_failures, recovered) == (1, [])
    db_session.refresh(execution)
    assert execution.error == UNTRACKED_INTERRUPTION


def test_other_adapters_still_spend_their_single_attempt(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    execution.adapter = "model_inference"
    db_session.add(execution)
    db_session.commit()
    _claim(db_session, execution)
    _kill_worker(db_session, execution)

    outcome, recovered = _sweep(db_session)

    assert (outcome.attempt_cap_failures, recovered) == (1, [])
    db_session.refresh(execution)
    assert execution.failure_kind == FAILURE_ATTEMPT_CAP_EXCEEDED
    assert execution.error == "abandoned after 1 of 1 attempts"


# The worker's shutdown path.


def test_an_interrupted_attempt_that_changed_nothing_goes_back_to_the_queue(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    claim = _claim(db_session, execution)

    record_execution_interruption(
        _sessions(db_session),
        execution_id=execution.id,
        lease_token=claim.lease_token,
        message="worker interrupted: Shutdown",
    )

    db_session.refresh(execution)
    db_session.refresh(run)
    assert (execution.status, execution.failure_kind) == ("queued", FAILURE_INTERRUPTED)
    assert (execution.attempt_count, execution.lease_token) == (0, None)
    assert run.status == "executing"
    # Marked interrupted, recovery offers it at once rather than after the
    # queued grace a fresh row waits out.
    outcome, recovered = _sweep(db_session)
    assert recovered == [{"run_id": execution.id, "project_branch_id": None}]


def test_an_interrupted_attempt_that_changed_data_fails_the_operation(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    claim = _claim(db_session, execution)
    _agent_changed(db_session, run.id, "create_entity")

    record_execution_interruption(
        _sessions(db_session),
        execution_id=execution.id,
        lease_token=claim.lease_token,
        message="worker interrupted: Shutdown",
    )

    db_session.refresh(execution)
    db_session.refresh(run)
    assert (execution.status, execution.failure_kind) == ("failed", FAILURE_INTERRUPTED)
    assert run.status == "failed"
    assert run.error == execution.error
    assert "create_entity x1" in (run.error or "")


@pytest.mark.parametrize("changed", [False, True])
def test_the_actor_records_a_shutdown_during_the_agent(
    db_session: Session, project: Project, admin_user, monkeypatch, changed: bool
) -> None:
    """End to end through the actor: a deploy's Shutdown lands mid-agent."""
    run, execution = _executing_run(db_session, project, admin_user, monkeypatch)
    notified: list[str] = []

    def agent_interrupted_by_deploy(session, *, run, operation_type, sink):
        notified.append("agent")
        run_id = run.id
        # As the real invocation does before its agent loop starts.
        session.commit()
        if changed:
            _agent_changed(db_session, run_id, "create_entity")
        raise Shutdown()

    @contextmanager
    def shutdown_notifications():
        notified.append("opted in")
        yield

    @contextmanager
    def lease(*_args, **_kwargs):
        yield SimpleNamespace(check=lambda: None, prepare_terminalization=lambda: None)

    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        agent_interrupted_by_deploy,
    )
    monkeypatch.setattr(worker_runtime, "interrupt_on_worker_shutdown", shutdown_notifications)
    monkeypatch.setattr(lifecycle, "run_lease", lease)
    monkeypatch.setattr(worker_runtime, "get_session", _sessions(db_session))

    with pytest.raises(Shutdown):
        worker.run_ontology_operation_execution.fn(str(execution.id))

    # The agent ran inside the per-message shutdown opt-in.
    assert notified == ["opted in", "agent"]
    db_session.expire_all()
    execution = db_session.get(OntologyOperationExecution, execution.id)
    run = db_session.get(OntologyOperationRun, run.id)
    assert execution is not None and run is not None
    if changed:
        assert (execution.status, run.status) == ("failed", "failed")
        assert "create_entity x1" in (run.error or "")
    else:
        assert (execution.status, run.status) == ("queued", "executing")
        assert execution.failure_kind == FAILURE_INTERRUPTED
