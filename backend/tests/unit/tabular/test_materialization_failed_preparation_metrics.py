"""Preparation diagnostics survive rollback without changing lifecycle ownership."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from backend.core.runtime import Claimed
from backend.modules.ontology.projection import async_runs
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

pytestmark = pytest.mark.integration


def test_actor_preserves_preparation_metrics_after_work_rollback(
    db_session, session_factory, project, monkeypatch
):
    import backend.workers.runtime as runtime
    from backend.workers import tabular_materialization as worker

    run = _queued_run(db_session, project)
    run.execution_options = {"retained": {"source": "unchanged"}}
    db_session.commit()
    exited = []

    def failing_work(**kwargs):
        timings = kwargs["stage_timings_sec"]
        timings.record("runtime.selected_rows_gather_native", 12.5, items=71, db_calls=0)
        timings.record("runtime.shadow_partition", 4.5, items=0)
        try:
            with session_factory() as work:
                work.execute(text("SELECT 1"))
                raise RuntimeError("original preparation failure")
        finally:
            exited.append("rolled back")

    @contextmanager
    def lease(**kwargs):
        yield None

    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(async_runs, "materialization_lease", lease)
    monkeypatch.setattr(worker, "execute_materialization_run", failing_work)
    with pytest.raises(RuntimeError, match="original preparation failure"):
        worker.run_tabular_materialization_actor.fn(str(run.id))
    db_session.refresh(run)
    assert exited == ["rolled back"]
    assert run.status == "failed"
    assert run.error == "original preparation failure"
    assert run.execution_options["retained"] == {"source": "unchanged"}
    metrics = run.execution_options["stage_timings"]
    assert metrics["seconds"]["runtime.selected_rows_gather_native"] == 12.5
    assert metrics["items"]["runtime.selected_rows_gather_native"] == 71
    assert metrics["items"]["runtime.shadow_partition"] == 0


def test_failed_metrics_cannot_cross_lease(db_session, session_factory, project):
    run = _queued_run(db_session, project)
    claim = async_runs.claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    async_runs.fail_run(
        session_factory,
        run_id=run.id,
        lease_token=uuid.uuid4(),
        message="stale worker",
        stage_timings={"seconds": {"wrong_attempt": 999}},
    )
    db_session.refresh(run)
    assert run.status == "running"
    assert "stage_timings" not in run.execution_options


def test_runner_keeps_empty_attempt_sink_on_preparation_exception(monkeypatch):
    from backend.modules.ontology.projection import runner
    from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings

    timings = StageTimings()
    policy = runner.ResolvedOntologyProjectionPolicy(
        policy_id="test",
        mode=runner.PROJECTION_POLICY_IMMEDIATE,
        target_asset_key="tabular_ontology",
        stage_order=runner.DEFAULT_PROJECTION_STAGE_ORDER,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.compile_ontology_contract",
        lambda *args, **kwargs: SimpleNamespace(mode="entities_only", status="ready", to_dict=dict),
    )

    def prepare(*args, **kwargs):
        assert kwargs["stage_timings_sec"] is timings
        timings.record("runtime.prepared", 3.0, items=9)
        raise RuntimeError("preparation failed")

    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", prepare)
    with pytest.raises(RuntimeError, match="preparation failed"):
        runner.run_tabular_mapping_projection(
            SimpleNamespace(),
            mapping=SimpleNamespace(project_id=uuid.uuid4()),
            datatable=SimpleNamespace(id=uuid.uuid4()),
            tenant_id=None,
            actor_id=None,
            trigger_kind="manual",
            policy=policy,
            stage_timings_sec=timings,
        )
    assert timings.item_counts["runtime.prepared"] == 9
    assert "pre_core.compile_ontology_contract" in timings
