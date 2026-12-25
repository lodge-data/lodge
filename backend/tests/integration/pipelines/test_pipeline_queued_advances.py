"""Scheduler and connector offers never race their uncommitted control writes."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineTrigger
from backend.modules.managed_pipelines.dispatch import triggers
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance
from backend.modules.managed_pipelines.dispatch.scheduler import advance_active_pipeline_runs
from backend.modules.managed_pipelines.runs.execution_entrypoints import start_pipeline_run
from backend.tests.integration.operations.test_pipeline_execution_transaction import _run
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import managed_pipelines as worker
from backend.workers.connectors.progress import advance_pipeline_for_connector_job

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("entrypoint", ["scheduler", "rescue_scheduler", "connector"])
@pytest.mark.parametrize("status", ["pending", "running"])
def test_control_entrypoints_offer_only_committed_runs(
    owner_engine, access_fixture, monkeypatch, entrypoint, status
):
    run_id = _run(owner_engine, access_fixture)
    with owner_engine.begin() as owner:
        owner.execute(
            text("UPDATE managed_pipeline_runs SET status=:status WHERE id=:id"),
            {"id": run_id, "status": status},
        )
    offered = []

    def offer(**kwargs):
        assert kwargs["run_id"] == run_id
        with owner_engine.begin() as observer:
            observer.execute(text("SET LOCAL lock_timeout='100ms'"))
            observer.execute(
                text("SELECT id FROM managed_pipeline_runs WHERE id=:id FOR UPDATE NOWAIT"),
                {"id": run_id},
            ).one()
        offered.append(kwargs)

    monkeypatch.setattr(worker, "enqueue_managed_pipeline_advance", offer)
    if entrypoint == "connector":
        advance_pipeline_for_connector_job(
            connector_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            dispatch_context={"source": "managed_pipeline", "pipeline_run_id": str(run_id)},
            session_factory=lambda: Session(owner_engine),
        )
    elif entrypoint == "rescue_scheduler":
        from backend.workers.scheduler import _tick_managed_pipeline_runs_in_scope

        with Session(owner_engine) as control:
            run = control.get(ManagedPipelineRun, run_id)
            run.aggregate_counts = {"scheduling": True}
            run.updated_at = datetime.now(timezone.utc) - timedelta(seconds=30)
            control.add(run)
            control.flush()
            assert _tick_managed_pipeline_runs_in_scope(control) >= 1
    else:
        with Session(owner_engine) as control:
            run = control.get(ManagedPipelineRun, run_id)
            run.aggregate_counts = {"scheduling": True}
            control.add(run)
            control.flush()
            summary = advance_active_pipeline_runs(control)
            assert summary.advanced_runs >= 1
            assert offered == []
            control.commit()
    assert len(offered) == 1
    assert offered[0]["tenant_id"] == access_fixture.tenant


def test_rollbacks_discard_only_their_queued_offers(owner_engine, access_fixture, monkeypatch):
    first = _run(owner_engine, access_fixture)
    second = _run(owner_engine, access_fixture)
    offered = []
    monkeypatch.setattr(
        worker, "enqueue_managed_pipeline_advance", lambda **kw: offered.append(kw["run_id"])
    )
    with Session(owner_engine) as control:
        queue_pipeline_advance(control, control.get(ManagedPipelineRun, first))
        with pytest.raises(RuntimeError):
            with control.begin_nested():
                queue_pipeline_advance(control, control.get(ManagedPipelineRun, second))
                raise RuntimeError("Reject this scheduling unit")
        with control.begin_nested():
            pass
        assert offered == []
        control.commit()
    assert offered == [first]
    with Session(owner_engine) as control:
        queue_pipeline_advance(control, control.get(ManagedPipelineRun, second))
        control.rollback()
        control.execute(text("SELECT 1"))
        control.commit()
    assert offered == [first]


@pytest.mark.parametrize("trigger_type", ["interval", "connector_completion"])
def test_trigger_kickoff_persists_run_before_offering_worker(
    owner_engine, access_fixture, monkeypatch, trigger_type
):
    existing = _run(owner_engine, access_fixture)
    connector_id, job_id = uuid.uuid4(), uuid.uuid4()
    offered = []

    def offer(**kwargs):
        with Session(owner_engine) as observer:
            committed = observer.get(ManagedPipelineRun, kwargs["run_id"])
            assert committed is not None and committed.status == "pending"
        offered.append(kwargs["run_id"])

    monkeypatch.setattr(worker, "enqueue_managed_pipeline_advance", offer)
    with Session(owner_engine) as control:
        run = control.get(ManagedPipelineRun, existing)
        trigger = ManagedPipelineTrigger(
            tenant_id=access_fixture.tenant,
            project_id=access_fixture.project,
            definition_id=run.definition_id,
            trigger_key=uuid.uuid4().hex,
            trigger_type=trigger_type,
            display_name="Kickoff",
            config=(
                {"interval_minutes": 1}
                if trigger_type == "interval"
                else {"connector_id": str(connector_id)}
            ),
        )
        control.add(trigger)
        control.commit()
        if trigger_type == "interval":
            result = triggers.dispatch_due_pipeline_triggers(
                control, start_pipeline_run_fn=start_pipeline_run
            )
        else:
            result = triggers.dispatch_pipeline_triggers_for_connector_completion(
                control,
                start_pipeline_run_fn=start_pipeline_run,
                connector_id=connector_id,
                job_id=job_id,
            )
        assert result.dispatched_runs == 1 and result.failed_runs == 0
        assert offered == []
        control.commit()
    assert len(offered) == 1 and offered[0] != existing
