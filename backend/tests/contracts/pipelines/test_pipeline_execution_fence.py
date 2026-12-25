"""Only an exclusive governed worker may recover departed inline execution."""

from contextlib import nullcontext

import pytest
from psycopg2 import Error as DriverError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.core.jobs.cancel_flag import set_run_cancel_flag
from backend.core.middleware.principal_context import get_access_principal
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineRunNode,
)
from backend.modules.managed_pipelines.runs import execution, node_dispatch
from backend.modules.managed_pipelines.runs.execution_fence import holds_execution_lock
from backend.modules.managed_pipelines.runs.streaming import LOCK_WAIT_PHASE
from backend.modules.permissions.data_access.record_admission import assert_governed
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
from backend.workers import managed_pipelines as worker
from backend.workers.pipeline_session import pipeline_execution_session

pytestmark = [pytest.mark.contract, pytest.mark.integration]


def _transform_run(owner_engine, fixture, *, orphan=False, max_attempts=2):
    run_id = _run(owner_engine, fixture)
    with Session(owner_engine) as owner:
        node = owner.exec(
            select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
        ).one()
        definition = owner.get(ManagedPipelineDefinition, node.definition_id)
        definition.retry_policy = {"max_attempts": max_attempts}
        definition_node = owner.exec(
            select(ManagedPipelineNode).where(
                ManagedPipelineNode.definition_id == node.definition_id
            )
        ).one()
        definition_node.node_type = node.node_type = "transform_run"
        if orphan:
            node.status = "running"
            node.attempt_count = 1
            node.counts = {
                "phase": "executing",
                "input_row_count": 5,
                "exact_prior": list(range(100)),
            }
        owner.add(node)
        owner.add(definition)
        owner.add(definition_node)
        owner.commit()
    return run_id


def _worker(monkeypatch):
    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker, "hold_drain_lease", lambda *a, **k: nullcontext())


def test_real_execution_lock_survives_commit_and_rejects_live_duplicate(
    owner_engine, access_fixture, runtime_sessions
):
    run_id = _run(owner_engine, access_fixture)
    with pipeline_execution_session(run_id) as first:
        assert_governed(first)
        assert holds_execution_lock(first, run_id)
        pid = first.scalar(text("SELECT pg_backend_pid()"))
        first.commit()
        assert first.scalar(text("SELECT pg_backend_pid()")) == pid
        assert holds_execution_lock(first, run_id)
        with pipeline_execution_session(run_id) as duplicate:
            assert duplicate is None
        first.rollback()
        assert holds_execution_lock(first, run_id)
    with pipeline_execution_session(run_id) as next_worker:
        assert next_worker is not None
        assert_governed(next_worker)
        assert holds_execution_lock(next_worker, run_id)


@pytest.mark.parametrize("disconnect", [False, True], ids=["aborted-tx", "lost-connection"])
def test_lock_cleanup_preserves_original_error_and_never_reuses_replacement_connection(
    owner_engine, access_fixture, runtime_sessions, disconnect
):
    run_id = _run(owner_engine, access_fixture)
    with pytest.raises((DBAPIError, DriverError)) as failure:
        with pipeline_execution_session(run_id) as work:
            pid = work.scalar(text("SELECT pg_backend_pid()"))
            work.commit()
            if disconnect:
                with owner_engine.begin() as owner:
                    assert owner.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
                work.execute(text("SELECT 1"))
            else:
                work.execute(text("SELECT 1 / 0"))
    if not disconnect:
        assert failure.value.orig.pgcode == "22012"
    with pipeline_execution_session(run_id) as resumed:
        assert resumed is not None and holds_execution_lock(resumed, run_id)
        assert_governed(resumed)


def test_invalidated_execution_cannot_continue_on_a_replacement_connection(
    owner_engine, access_fixture, runtime_sessions
):
    run_id = _run(owner_engine, access_fixture)
    with pipeline_execution_session(run_id) as work:
        work.connection().invalidate()
        work.rollback()
        with pytest.raises(RuntimeError, match="execution connection was lost"):
            work.execute(text("SELECT 1"))
    with pipeline_execution_session(run_id) as resumed:
        assert resumed is not None and holds_execution_lock(resumed, run_id)


@pytest.mark.parametrize("condition", ["resume", "cap", "cancel", "unlocked"])
def test_normal_worker_advance_recovers_committed_running_transform_under_fence(
    owner_engine, access_fixture, runtime_sessions, monkeypatch, condition
):
    run_id = _transform_run(
        owner_engine, access_fixture, orphan=True, max_attempts=1 if condition == "cap" else 2
    )
    _worker(monkeypatch)
    produced = []

    def produce(session, **kwargs):
        assert_governed(session)
        assert get_access_principal() == access_fixture.principal
        produced.append(kwargs["run_node"].attempt_count)
        _produce(session, **kwargs)

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", produce)
    if condition == "cancel":
        set_run_cancel_flag(run_id)
    if condition == "unlocked":
        # Direct library calls do not establish that an existing worker left.
        from backend.core.middleware.principal_context import principal_scope
        from backend.core.middleware.tenant_context import tenant_scope
        from backend.models.projects.projects import Project
        from backend.workers import runtime

        with (
            tenant_scope(access_fixture.tenant),
            principal_scope(access_fixture.principal),
            runtime.get_session() as unfenced,
        ):
            project = unfenced.get(Project, access_fixture.project)
            execution.advance_pipeline_run(unfenced, project=project, run_id=run_id)
            unfenced.commit()
    else:
        worker.advance_managed_pipeline_run.fn(str(run_id))
    with pipeline_execution_session(run_id) as check:
        node = check.exec(
            select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
        ).one()
        if condition == "resume":
            assert produced == [2] and node.status == "succeeded"
            assert node.error_samples[0]["previous_counts"]["exact_prior"] == list(range(100))
        else:
            assert not produced
            assert (
                node.status
                == {"cap": "failed", "cancel": "cancelled", "unlocked": "running"}[condition]
            )
            assert node.attempt_count == 1


def test_closed_savepoint_lock_timeout_rolls_back_before_failure_status_write(
    owner_engine, access_fixture, runtime_sessions, monkeypatch
):
    run_id = _transform_run(owner_engine, access_fixture)
    _worker(monkeypatch)
    attempts, offered = [], []
    monkeypatch.setattr(worker, "enqueue_managed_pipeline_advance", lambda **kw: offered.append(kw))
    with owner_engine.begin() as holder:
        holder.execute(text("SELECT pg_advisory_xact_lock(957301)"))

        def dispatch(session, **kwargs):
            if attempts:
                return _produce(session, **kwargs)
            node = kwargs["run_node"]
            node.status = "running"
            node.counts = {"phase": "executing"}
            session.add(node)
            session.commit()
            session.execute(text("SET LOCAL lock_timeout='25ms'"))
            try:
                session.execute(text("SELECT pg_advisory_xact_lock(957301)"))
            except DBAPIError as exc:
                attempts.append(exc)
                holder.rollback()
                raise

        monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", dispatch)
        worker.advance_managed_pipeline_run.fn(str(run_id))
    assert len(attempts) == 1 and attempts[0].orig.pgcode == "55P03"
    with pipeline_execution_session(run_id) as check:
        node = check.exec(
            select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
        ).one()
        # The step waits for the other writer, and its attempt is returned.
        assert (node.status, node.attempt_count) == ("pending", 0)
        assert node.counts["phase"] == LOCK_WAIT_PHASE
        assert "lock timeout" in node.counts["detail"]
        assert "current transaction is aborted" not in node.counts["detail"]
    assert [offer["run_id"] for offer in offered] == [run_id]
    worker.advance_managed_pipeline_run.fn(str(run_id))
    with pipeline_execution_session(run_id) as check:
        node = check.exec(
            select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
        ).one()
        assert node.status == "succeeded" and node.attempt_count == 1
