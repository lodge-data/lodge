"""A deploy that stops a pipeline run mid-step loses only the step in flight.

Oct 29 2026: pipeline advances held their drain lease without
``resume=handoff``, so the deployer kept the worker on the old release for
over an hour. They now carry it. These tests are why that is honest: a run
killed mid-step resumes on the next worker without redoing finished steps,
and without charging the interrupted step's retry budget.
"""

from contextlib import contextmanager

import pytest
from dramatiq.middleware import Shutdown
from sqlmodel import Session, select

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
)
from backend.modules.managed_pipelines.runs import handoff, node_dispatch
from backend.tests.integration.operations.test_pipeline_execution_transaction import (
    _produce,
    _run,
)
from backend.tests.integration.operations.test_pipeline_execution_transaction import (
    _remove_pipeline_edges as _remove_pipeline_edges,
)
from backend.tests.integration.operations.test_pipeline_execution_transaction import (
    runtime_sessions as runtime_sessions,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.data_access import hold_record
from backend.workers import managed_pipelines as worker

pytestmark = [pytest.mark.contract, pytest.mark.integration]


@pytest.fixture
def handoff_worker(monkeypatch, redis_client):
    """The real actor, with its lease, settings refresh and broker send observed."""

    leases: list[dict] = []
    offered: list[dict] = []

    @contextmanager
    def lease(kind, **kwargs):
        leases.append({"kind": kind, **kwargs})
        yield "job:active:managed-pipeline:test"

    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker, "hold_drain_lease", lease)
    monkeypatch.setattr(worker, "enqueue_managed_pipeline_advance", lambda **kw: offered.append(kw))
    monkeypatch.setattr(handoff, "get_redis", lambda: redis_client)
    return leases, offered


def _two_transform_steps(owner_engine, fixture, *, max_attempts=1):
    """Two independent steps, executed in order, with no retry budget to spare."""

    run_id = _run(owner_engine, fixture, nodes=2)
    with Session(owner_engine) as owner:
        nodes = owner.exec(
            select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
        ).all()
        definition = owner.get(ManagedPipelineDefinition, nodes[0].definition_id)
        definition.retry_policy = {"max_attempts": max_attempts}
        owner.add(definition)
        for definition_node in owner.exec(
            select(ManagedPipelineNode).where(ManagedPipelineNode.definition_id == definition.id)
        ).all():
            definition_node.node_type = "transform_run"
            owner.add(definition_node)
        for node in nodes:
            node.node_type = "transform_run"
            owner.add(node)
        owner.commit()
    return run_id


def _start_executing(session, run_node):
    """What a transform step commits before it runs (runtime/transform.py)."""

    run_node.status = "running"
    run_node.counts = {"phase": "executing", "input_row_count": 7}
    session.add(run_node)
    session.commit()


def _steps(owner_engine, run_id):
    with Session(owner_engine) as owner:
        return {
            node.node_key: node
            for node in owner.exec(
                select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
            ).all()
        }


def test_shutdown_mid_step_keeps_finished_steps_and_resumes_on_the_next_worker(
    owner_engine, access_fixture, runtime_sessions, handoff_worker, monkeypatch
):
    leases, offered = handoff_worker
    run_id = _two_transform_steps(owner_engine, access_fixture)
    dispatched: list[str] = []

    def killed_mid_second_step(session, **kwargs):
        run_node = kwargs["run_node"]
        dispatched.append(run_node.node_key)
        if run_node.node_key == "produce0":
            return _produce(session, **kwargs)
        _start_executing(session, run_node)
        # SIGTERM lands while the second step's statement is running.
        raise Shutdown()

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", killed_mid_second_step)

    with pytest.raises(Shutdown):
        worker.advance_managed_pipeline_run.fn(str(run_id))

    steps = _steps(owner_engine, run_id)
    # The finished step was checkpointed before the second one started.
    assert steps["produce0"].status == "succeeded"
    # The interrupted step is back in line, its attempt refunded.
    assert steps["produce1"].status == "pending"
    assert steps["produce1"].attempt_count == 0
    assert steps["produce1"].error_samples[-1]["kind"] == "WorkerShutdownHandoff"
    assert steps["produce1"].error_samples[-1]["previous_counts"]["input_row_count"] == 7
    assert [offer["run_id"] for offer in offered] == [run_id]
    assert leases[0]["resumable"] is True

    # The next worker, on the new release.
    dispatched.clear()
    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce_recording(dispatched))
    worker.advance_managed_pipeline_run.fn(str(run_id))

    steps = _steps(owner_engine, run_id)
    assert dispatched == ["produce1"]
    assert {node.status for node in steps.values()} == {"succeeded"}
    assert steps["produce1"].attempt_count == 1
    # It finishes exactly as the same pipeline does when nothing interrupts it.
    control_id = _two_transform_steps(owner_engine, access_fixture)
    worker.advance_managed_pipeline_run.fn(str(control_id))
    with Session(owner_engine) as owner:
        resumed, control = (
            owner.get(ManagedPipelineRun, run_id),
            owner.get(ManagedPipelineRun, control_id),
        )
        assert control.status != "failed"
        assert (resumed.status, resumed.terminal_error_summary) == (
            control.status,
            control.terminal_error_summary,
        )


def test_shutdown_before_the_next_step_writes_still_keeps_the_finished_one(
    owner_engine, access_fixture, runtime_sessions, handoff_worker, monkeypatch
):
    """Only the per-step checkpoint makes the first step durable here."""

    run_id = _two_transform_steps(owner_engine, access_fixture)

    def killed_between_steps(session, **kwargs):
        if kwargs["run_node"].node_key == "produce0":
            return _produce(session, **kwargs)
        raise Shutdown()

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", killed_between_steps)
    with pytest.raises(Shutdown):
        worker.advance_managed_pipeline_run.fn(str(run_id))

    steps = _steps(owner_engine, run_id)
    assert steps["produce0"].status == "succeeded"
    assert (steps["produce1"].status, steps["produce1"].attempt_count) == ("pending", 0)

    dispatched: list[str] = []
    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce_recording(dispatched))
    worker.advance_managed_pipeline_run.fn(str(run_id))
    assert dispatched == ["produce1"]


def test_sigkill_after_shutdown_marker_resumes_without_charging_the_step(
    owner_engine, access_fixture, runtime_sessions, handoff_worker, monkeypatch, redis_client
):
    """A statement that outlasts the grace dies with the process; no handoff runs."""

    run_id = _two_transform_steps(owner_engine, access_fixture)

    def first_finishes_then_process_dies(session, **kwargs):
        run_node = kwargs["run_node"]
        if run_node.node_key == "produce0":
            return _produce(session, **kwargs)
        _start_executing(session, run_node)
        # The worker's shutdown hook ran, then the process was SIGKILLed.
        with handoff.advancing(run_id):
            handoff.mark_inflight_for_shutdown()
        raise SystemExit("SIGKILL")

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", first_finishes_then_process_dies)
    with pytest.raises(SystemExit):
        worker.advance_managed_pipeline_run.fn(str(run_id))
    assert _steps(owner_engine, run_id)["produce1"].status == "running"

    dispatched: list[str] = []
    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce_recording(dispatched))
    worker.advance_managed_pipeline_run.fn(str(run_id))

    steps = _steps(owner_engine, run_id)
    # max_attempts=1: without the marker this step would have failed the run.
    assert dispatched == ["produce1"]
    assert {node.status for node in steps.values()} == {"succeeded"}
    assert redis_client.get(f"lodge:pipeline_run_handoff:{run_id}") is None


def test_worker_crash_without_a_marker_is_still_charged(
    owner_engine, access_fixture, runtime_sessions, handoff_worker, monkeypatch
):
    """An OOM or crash loop leaves no marker and keeps its retry budget meaning."""

    run_id = _two_transform_steps(owner_engine, access_fixture)

    def first_finishes_then_crash(session, **kwargs):
        run_node = kwargs["run_node"]
        if run_node.node_key == "produce0":
            return _produce(session, **kwargs)
        _start_executing(session, run_node)
        raise SystemExit("OOM")

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", first_finishes_then_crash)
    with pytest.raises(SystemExit):
        worker.advance_managed_pipeline_run.fn(str(run_id))

    dispatched: list[str] = []
    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce_recording(dispatched))
    worker.advance_managed_pipeline_run.fn(str(run_id))

    steps = _steps(owner_engine, run_id)
    assert dispatched == []
    assert steps["produce0"].status == "succeeded"
    assert steps["produce1"].status == "failed"


def _produce_recording(dispatched: list[str]):
    def produce(session, **kwargs):
        dispatched.append(kwargs["run_node"].node_key)
        return _produce(session, **kwargs)

    return produce


def test_step_hidden_by_an_access_refresh_resumes_without_failing_the_run(
    owner_engine, access_fixture, runtime_sessions, handoff_worker, monkeypatch, redis_client
):
    """A held workflow hides the run's own steps from its advance.

    The step's failure handler then could not reload its own row
    (ObjectDeletedError) and the run failed as "Lodge hit an internal error".
    The advance can record nothing while it cannot see its steps, so it goes
    again once access catches up, without charging the step.
    """

    _leases, offered = handoff_worker
    run_id = _two_transform_steps(owner_engine, access_fixture)
    with Session(owner_engine) as owner:
        workflow = owner.get(ManagedPipelineRun, run_id).definition_id

    def refresh_starts_mid_second_step(session, **kwargs):
        run_node = kwargs["run_node"]
        if run_node.node_key == "produce0":
            return _produce(session, **kwargs)
        _start_executing(session, run_node)
        # Another write leaves the workflow held until it is classified, and the
        # step's own write is refused meanwhile.
        hold_record(
            owner_engine, access_fixture.project, "workflow_automation", workflow, held=True
        )
        raise RuntimeError("lineage edge refused while project access updates")

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", refresh_starts_mid_second_step)
    worker.advance_managed_pipeline_run.fn(str(run_id))
    hold_record(owner_engine, access_fixture.project, "workflow_automation", workflow, held=False)

    steps = _steps(owner_engine, run_id)
    with Session(owner_engine) as owner:
        assert owner.get(ManagedPipelineRun, run_id).status == "running"
    assert steps["produce0"].status == "succeeded"
    assert steps["produce1"].status == "running"
    assert [offer["run_id"] for offer in offered] == [run_id]
    marker = redis_client.get(f"lodge:pipeline_run_handoff:{run_id}")
    assert (marker.decode() if isinstance(marker, bytes) else marker) == "access_refresh"

    dispatched: list[str] = []
    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce_recording(dispatched))
    worker.advance_managed_pipeline_run.fn(str(run_id))

    steps = _steps(owner_engine, run_id)
    # max_attempts=1: charged, this step would have failed the run.
    assert dispatched == ["produce1"]
    assert {node.status for node in steps.values()} == {"succeeded"}
    assert steps["produce1"].attempt_count == 1
    assert any(
        sample.get("kind") == "AccessRefreshHandoff"
        for sample in steps["produce1"].error_samples or []
    )
    assert redis_client.get(f"lodge:pipeline_run_handoff:{run_id}") is None
