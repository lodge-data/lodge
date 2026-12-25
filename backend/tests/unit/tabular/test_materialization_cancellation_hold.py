"""Operator cancellation must survive automatic freshness sweeps."""

import pytest
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.ontology.projection.async_runs import (
    enqueue_materialization_run,
    request_run_cancellation,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    BOUNDED_RECOVERY_OPTION,
    MaterializationRefreshPaused,
)
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    refresh_stale_tabular_materializations,
)
from backend.tests.unit.tabular.test_async_materialization import _fixture
from backend.tests.unit.tabular.test_tabular_materialization_freshness import _seed_stale_mapping


@pytest.mark.parametrize("trigger", ["scheduled", "asset_graph"])
@pytest.mark.parametrize("terminal_status", ["cancelled", "failed"])
def test_cancel_holds_automatic_enqueue_but_manual_can_resume(
    db_session: Session, project: Project, trigger: str, terminal_status: str
) -> None:
    mapping, table = _fixture(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    run = enqueue_materialization_run(db_session, **args)
    db_session.commit()
    request_run_cancellation(db_session, run=run)
    db_session.commit()
    assert run.status == "cancelled"
    # A worker may fail while the operator request is in flight.
    run.status = terminal_status
    db_session.add(run)
    db_session.commit()
    with pytest.raises(MaterializationRefreshPaused):
        enqueue_materialization_run(db_session, **args, trigger_kind=trigger, force_rebuild=True)
    db_session.rollback()
    # A hold on one mapping must not stop a different mapping in the project.
    other, other_table = _fixture(db_session, project)
    assert (
        enqueue_materialization_run(
            db_session,
            mapping=other,
            datatable=other_table,
            tenant_id=project.tenant_id,
            actor_id=None,
            trigger_kind=trigger,
        ).status
        == "queued"
    )
    resumed = enqueue_materialization_run(db_session, **args)
    assert resumed.id != run.id
    assert resumed.status == "queued"
    assert enqueue_materialization_run(db_session, **args, trigger_kind=trigger).id == resumed.id


@pytest.mark.parametrize("bounded_recovery", [False, True])
def test_sweep_reports_operator_hold_without_dispatch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, bounded_recovery: bool
) -> None:
    fixture = _seed_stale_mapping(db_session, project, name="Paused")
    run = fixture["run"]
    run.status = "cancelled"
    if bounded_recovery:
        run.execution_options = {**run.execution_options, BOUNDED_RECOVERY_OPTION: {"version": 1}}
    else:
        run.cancel_requested_at = utcnow()
    db_session.add(run)
    db_session.commit()
    dispatched = []
    monkeypatch.setattr(
        "backend.workers.tabular_materialization.enqueue_tabular_materialization_run",
        lambda *args: dispatched.append(args),
    )
    result = refresh_stale_tabular_materializations(
        db_session,
        project=project,
        actor_id=None,
    )
    assert result["needs_operator_mappings"] == 1
    assert result["queued_mappings"] == 0
    assert result["failures"] == []
    assert dispatched == []


@pytest.mark.parametrize("trigger", ["scheduled", "asset_graph"])
@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_interrupted_bounded_recovery_retains_hold_after_manual_successor(
    db_session: Session, project: Project, trigger: str, status: str
) -> None:
    mapping, table = _fixture(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    cancelled = enqueue_materialization_run(db_session, **args)
    db_session.commit()
    request_run_cancellation(db_session, run=cancelled)
    db_session.commit()
    recovery = enqueue_materialization_run(db_session, **args)
    assert recovery.id != cancelled.id
    recovery.execution_options = {
        **recovery.execution_options,
        BOUNDED_RECOVERY_OPTION: {"version": 1},
    }
    recovery.status = status
    assert recovery.cancel_requested_at is None
    db_session.add(recovery)
    db_session.commit()
    with pytest.raises(MaterializationRefreshPaused):
        enqueue_materialization_run(db_session, **args, trigger_kind=trigger, force_rebuild=True)
    db_session.rollback()
    # An explicit manual request still works; automation cannot turn a bounded
    # repair failure into an unrestricted materialization.
    assert enqueue_materialization_run(db_session, **args).id != recovery.id


@pytest.mark.parametrize("trigger", ["scheduled", "asset_graph", "pipeline"])
def test_cancelling_a_pipeline_requested_run_does_not_hold_the_mapping(
    db_session: Session, project: Project, trigger: str
) -> None:
    mapping, table = _fixture(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    run = enqueue_materialization_run(db_session, **args, trigger_kind="pipeline")
    db_session.commit()
    request_run_cancellation(db_session, run=run)
    db_session.commit()
    assert run.status == "cancelled"

    successor = enqueue_materialization_run(db_session, **args, trigger_kind=trigger)

    assert successor.id != run.id
    assert successor.status == "queued"
