"""Tests for the split agent-task node execution path.

Dispatch (inside the pipeline advance) validates the node, seeds the
conversation, marks the node running, and enqueues one worker message.
Execution happens later on a worker in its own session via
``execute_dispatched_agent_task_node``. These tests cover the seam:
dispatch never runs the loop, the executor claims exactly once, gates run
on the executor path, and the worker actor reaches a terminal node state
and re-advances the run even on failure.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import pytest
from dramatiq.middleware import Shutdown
from sqlmodel import Session, select

import backend.modules.managed_pipelines.agent_task_runtime as runtime_module
import backend.workers.agent_tasks as agent_tasks_module
import backend.workers.managed_pipelines as managed_pipelines_worker_module
import backend.workers.runtime as workers_runtime_module
from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask, WorkflowAgentTaskRunManifest
from backend.models.communications.conversations import Message
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.execution_helpers import _agent_node_stale_kind
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

_OK_RESULT = {"final_text": "Done.", "events": [], "model_id": "test-model"}


def _make_dispatched_fixture(
    db_session: Session,
    project: Project,
    admin_user: User,
    retry_policy: dict[str, Any] | None = None,
) -> tuple[WorkflowAgentTask, ManagedPipelineRunNode, ExecutionNode]:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Summarize the week's activity.",
        output_contract={},
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.flush()
    definition_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add(
        ManagedPipelineDefinition(
            tenant_id=project.tenant_id,
            id=definition_id,
            project_id=project.id,
            name="Weekly audit report",
            active_version=1,
            retry_policy=retry_policy or {},
        )
    )
    db_session.flush()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            id=run_id,
            definition_id=definition_id,
            project_id=project.id,
            run_key=f"manual:{run_id}",
            definition_version=1,
            trigger_reason="manual",
            actor_id=admin_user.id,
        )
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run_id,
        definition_id=definition_id,
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="pending",
    )
    db_session.add(run_node)
    db_session.flush()
    definition_node = ExecutionNode(
        node_key="agent-report",
        node_type="agent_run",
        config={"agent_task_id": str(task.id), "static_input_assets": []},
        dependencies=[],
        enabled=True,
    )
    return task, run_node, definition_node


def _dispatch(
    db_session: Session,
    project: Project,
    admin_user: User,
    run_node: ManagedPipelineRunNode,
    definition_node: ExecutionNode,
) -> None:
    runtime_module.dispatch_agent_task_node(
        db_session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={run_node.node_key: run_node},
        actor_id=admin_user.id,
        now=datetime.now(timezone.utc),
    )


def _prepare_executor(
    monkeypatch: pytest.MonkeyPatch,
    definition_node: ExecutionNode,
    result: dict[str, Any] | Exception,
) -> list[dict[str, Any]]:
    """Point the executor's snapshot lookup at the in-test definition node
    and replace the agent loop; returns the loop's call log."""

    monkeypatch.setattr(
        runtime_module,
        "definition_nodes_for_run",
        lambda session, run: {definition_node.node_key: definition_node},
    )
    calls: list[dict[str, Any]] = []

    def fake_run_agent_task(session: Session, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(runtime_module, "_run_agent_task", fake_run_agent_task)
    return calls


def test_dispatch_enqueues_worker_message_without_running_loop(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)

    def fail_run_agent_task(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("dispatch must not run the agent loop inline")

    monkeypatch.setattr(runtime_module, "_run_agent_task", fail_run_agent_task)
    sent: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        agent_tasks_module.execute_agent_task_node,
        "send",
        lambda *args: sent.append(args),
    )

    _dispatch(db_session, project, admin_user, run_node, definition_node)

    assert run_node.status == "running"
    assert sent == [(str(run_node.id), str(run_node.run_id), str(admin_user.id))]
    counts = run_node.counts or {}
    assert counts["agent_task_id"] == str(task.id)
    conversation_id = uuid.UUID(counts["conversation_id"])
    seeded = db_session.exec(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .where(Message.role == "user")
    ).all()
    assert len(seeded) == 1
    assert task.goal_prompt in (seeded[0].content or "")


def test_executor_runs_loop_and_marks_node_succeeded(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)

    calls = _prepare_executor(
        monkeypatch,
        definition_node,
        dict(_OK_RESULT),
    )
    monkeypatch.setattr(runtime_module, "COMPLETION_GATES", ())

    runtime_module.execute_dispatched_agent_task_node(db_session, run_node_id=run_node.id)

    db_session.refresh(run_node)
    assert len(calls) == 1
    assert calls[0]["question"], "executor must re-derive the seeded question"
    assert run_node.status == "succeeded"
    counts = run_node.counts or {}
    assert counts["phase"] == "complete"
    roles = [asset["role"] for asset in run_node.output_assets or []]
    assert roles[:2] == ["agent_task_conversation", "agent_task_run_manifest"]
    manifest = db_session.exec(
        select(WorkflowAgentTaskRunManifest).where(
            WorkflowAgentTaskRunManifest.run_node_id == run_node.id
        )
    ).one()
    assert manifest.manifest["final_text"] == "Done."
    assert manifest.manifest["agent_task"]["id"] == str(task.id)


def test_executor_claims_exactly_once(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)

    calls = _prepare_executor(
        monkeypatch,
        definition_node,
        dict(_OK_RESULT),
    )
    monkeypatch.setattr(runtime_module, "COMPLETION_GATES", ())

    runtime_module.execute_dispatched_agent_task_node(db_session, run_node_id=run_node.id)
    # A duplicate delivery of the same message must not run the loop again.
    runtime_module.execute_dispatched_agent_task_node(db_session, run_node_id=run_node.id)

    assert len(calls) == 1


def test_executor_skips_node_that_is_not_running(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    calls = _prepare_executor(
        monkeypatch,
        definition_node,
        dict(_OK_RESULT),
    )
    # Persist the fixture (savepoint) so the executor's claim-guard rollback
    # cannot discard it — in production these rows are already committed.
    db_session.commit()

    # Never dispatched: still pending.
    runtime_module.execute_dispatched_agent_task_node(db_session, run_node_id=run_node.id)

    db_session.refresh(run_node)
    assert run_node.status == "pending"
    assert not calls


def test_executor_runs_completion_gates(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)
    _prepare_executor(
        monkeypatch,
        definition_node,
        dict(_OK_RESULT),
    )

    def failing_gate(context: Any) -> None:
        raise ManagedPipelineValidationError("agent did not establish goal tracking")

    monkeypatch.setattr(runtime_module, "COMPLETION_GATES", (failing_gate,))

    with pytest.raises(
        ManagedPipelineValidationError, match="agent did not establish goal tracking"
    ):
        runtime_module.execute_dispatched_agent_task_node(db_session, run_node_id=run_node.id)

    # The worker actor owns failure marking; the executor leaves the node
    # running so the actor's handler can record the terminal state.
    assert run_node.status == "running"


def test_worker_actor_marks_failure_and_reenqueues_advance(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)
    # The advance loop increments attempt_count before dispatching; with the
    # default single-attempt policy this failure must be terminal. Committed,
    # not flushed: the actor rolls its session back before disposition, and
    # in production dispatch state is durable by then.
    run_node.attempt_count = 1
    db_session.add(run_node)
    db_session.commit()

    @contextmanager
    def fake_get_session() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(workers_runtime_module, "get_session", fake_get_session)

    def exploding_executor(session: Session, *, run_node_id: uuid.UUID) -> None:
        raise RuntimeError("connection reset mid-generation")

    monkeypatch.setattr(
        runtime_module, "execute_dispatched_agent_task_node", exploding_executor
    )
    advanced: list[dict[str, Any]] = []
    monkeypatch.setattr(
        managed_pipelines_worker_module,
        "enqueue_managed_pipeline_advance",
        lambda **kwargs: advanced.append(kwargs),
    )

    agent_tasks_module.execute_agent_task_node(
        str(run_node.id), str(run_node.run_id), str(admin_user.id)
    )

    db_session.refresh(run_node)
    # Default retry policy allows a single attempt, so the generic error
    # marks the node failed rather than resetting it.
    assert run_node.status == "failed"
    samples = run_node.error_samples or []
    assert samples and "connection reset mid-generation" in samples[0]["message"]
    assert [call["run_id"] for call in advanced] == [run_node.run_id]
    assert advanced[0]["actor_id"] == admin_user.id


def test_worker_actor_reenqueues_advance_on_success(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)

    @contextmanager
    def fake_get_session() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(workers_runtime_module, "get_session", fake_get_session)
    executed: list[uuid.UUID] = []
    monkeypatch.setattr(
        runtime_module,
        "execute_dispatched_agent_task_node",
        lambda session, *, run_node_id: executed.append(run_node_id),
    )
    advanced: list[dict[str, Any]] = []
    monkeypatch.setattr(
        managed_pipelines_worker_module,
        "enqueue_managed_pipeline_advance",
        lambda **kwargs: advanced.append(kwargs),
    )

    agent_tasks_module.execute_agent_task_node(
        str(run_node.id), str(run_node.run_id), str(admin_user.id)
    )

    assert executed == [run_node.id]
    db_session.refresh(run_node)
    assert run_node.status == "running"
    assert [call["run_id"] for call in advanced] == [run_node.run_id]


def test_worker_actor_interrupt_requeues_node_without_consuming_budget(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)
    run_node.attempt_count = 1
    db_session.add(run_node)
    db_session.flush()

    @contextmanager
    def fake_get_session() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(workers_runtime_module, "get_session", fake_get_session)

    def interrupted_executor(session: Session, *, run_node_id: uuid.UUID) -> None:
        raise Shutdown("worker restarting for a deploy")

    monkeypatch.setattr(
        runtime_module, "execute_dispatched_agent_task_node", interrupted_executor
    )
    advanced: list[dict[str, Any]] = []
    monkeypatch.setattr(
        managed_pipelines_worker_module,
        "enqueue_managed_pipeline_advance",
        lambda **kwargs: advanced.append(kwargs),
    )

    # The actor re-raises the interrupt so dramatiq's own handling runs.
    with pytest.raises(Shutdown):
        agent_tasks_module.execute_agent_task_node(
            str(run_node.id), str(run_node.run_id), str(admin_user.id)
        )

    db_session.refresh(run_node)
    assert run_node.status == "pending"
    assert run_node.attempt_count == 0, "an interrupt must hand the attempt back"
    assert run_node.counts == {}, "the reset must clear the execution claim"
    assert [call["run_id"] for call in advanced] == [run_node.run_id]


def test_failure_disposition_resets_node_while_retry_budget_remains(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(
        db_session, project, admin_user, retry_policy={"max_attempts": 3}
    )
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)
    run_node.attempt_count = 1
    db_session.add(run_node)
    db_session.flush()

    runtime_module.record_agent_node_failure(
        db_session, run_node_id=run_node.id, exc=RuntimeError("provider 500")
    )

    db_session.refresh(run_node)
    assert run_node.status == "pending"
    samples = run_node.error_samples or []
    assert samples and "provider 500" in samples[0]["message"]


def test_failure_disposition_maps_gate_errors_to_blocked_status(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _task, run_node, definition_node = _make_dispatched_fixture(db_session, project, admin_user)
    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    _dispatch(db_session, project, admin_user, run_node, definition_node)
    monkeypatch.setattr(
        runtime_module,
        "definition_nodes_for_run",
        lambda session, run: {definition_node.node_key: definition_node},
    )

    runtime_module.record_agent_node_failure(
        db_session,
        run_node_id=run_node.id,
        exc=ManagedPipelineValidationError("agent goal is not complete (status: blocked)"),
    )

    db_session.refresh(run_node)
    assert run_node.status == "blocked"


def test_agent_node_stale_kind_classification() -> None:
    now = datetime.now(timezone.utc)
    node = ManagedPipelineRunNode(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="agent-report",
        node_type="agent_run",
        status="running",
    )

    assert _agent_node_stale_kind(node, now) is None, "never started: not stale"

    node.started_at = now - timedelta(hours=1)
    assert _agent_node_stale_kind(node, now) is None, "recently dispatched: not stale"

    node.started_at = now - timedelta(hours=25)
    assert _agent_node_stale_kind(node, now) == "unclaimed", "lost message backstop"

    node.counts = {"execution_claimed_at": (now - timedelta(hours=1)).isoformat()}
    assert _agent_node_stale_kind(node, now) is None, "claimed and within the time limit"

    node.counts = {"execution_claimed_at": (now - timedelta(hours=8)).isoformat()}
    assert _agent_node_stale_kind(node, now) == "claimed", "worker died holding the claim"
