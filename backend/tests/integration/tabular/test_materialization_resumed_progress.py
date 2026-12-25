"""A resumed attempt counts new work above its durable progress baseline."""

from datetime import timedelta
from unittest.mock import Mock

import pytest

from backend.core.runtime import Claimed, RunLeaseLost, handoff_interrupted_run
from backend.models.base import utcnow
from backend.modules.ontology.projection import materialization_progress as progress_module
from backend.modules.ontology.projection.async_runs import RUN_KIND, claim_materialization_run
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

pytestmark = pytest.mark.integration


def test_resumed_advance_moves_clock_without_recounting_old_work(
    db_session, session_factory, project
):
    run = _queued_run(db_session, project)
    first = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(first, Claimed)
    run.work_units_done = 4_000_000
    run.progress_at = utcnow() - timedelta(hours=1)
    db_session.add(run)
    db_session.commit()
    handoff_interrupted_run(db_session, RUN_KIND, run.id, lease_token=first.lease_token)
    db_session.commit()
    second = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(second, Claimed)
    db_session.commit()
    db_session.refresh(run)
    initial_progress = run.progress_at
    clock = [0.0]
    factory = Mock(side_effect=session_factory)
    progress = progress_module.MaterializationProgress(
        factory, run_id=run.id, lease_token=second.lease_token, clock=lambda: clock[0]
    )
    progress.report("persisting_entities", 0, 450_000)
    db_session.refresh(run)
    assert (run.work_units_done, run.progress_at) == (4_000_000, initial_progress)
    assert factory.call_count == 2  # One seed SELECT and one ordinary progress write.
    clock[0] = 6
    progress.report("persisting_entities", 10_000, 450_000)
    db_session.refresh(run)
    assert run.work_units_done == 4_010_000
    assert run.progress_at > initial_progress
    advanced = run.progress_at
    clock[0] = 12
    progress.report("persisting_entities", 10_000, 450_000)
    db_session.refresh(run)
    assert (run.work_units_done, run.progress_at) == (4_010_000, advanced)
    assert factory.call_count == 4  # Baseline is not reread on each callback.
    progress.report("persisting_identifier_claims", 0, 10_000)
    db_session.refresh(run)
    assert run.progress_at == advanced
    stale = progress_module.MaterializationProgress(
        session_factory, run_id=run.id, lease_token=first.lease_token
    )
    with pytest.raises(RunLeaseLost):
        stale.report("persisting_entities", 1, 450_000)
    db_session.refresh(run)
    assert (run.work_units_done, run.progress_at) == (4_010_000, advanced)
    handoff_interrupted_run(db_session, RUN_KIND, run.id, lease_token=second.lease_token)
    db_session.commit()
    third = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(third, Claimed)
    db_session.commit()
    with pytest.raises(RunLeaseLost):
        progress.report("next_phase", 1, 1)
    db_session.refresh(run)
    assert run.work_units_done == 4_010_000


@pytest.mark.parametrize("cancel_after_failure", [False, True])
def test_failed_baseline_read_retries_without_publishing_zero(
    db_session, session_factory, project, monkeypatch, cancel_after_failure
):
    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    run.work_units_done = 900_000
    db_session.add(run)
    db_session.commit()
    real_read = progress_module._read_owned_work_units
    attempts = []

    def read(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("temporary progress connection unavailable")
        return real_read(*args, **kwargs)

    monkeypatch.setattr(progress_module, "_read_owned_work_units", read)
    progress = progress_module.MaterializationProgress(
        session_factory, run_id=run.id, lease_token=claim.lease_token
    )
    progress.report("persisting_entities", 10, 100)
    db_session.refresh(run)
    assert run.work_units_done == 900_000
    if cancel_after_failure:
        run.cancel_requested_at = utcnow()
        db_session.add(run)
        db_session.commit()
        with pytest.raises(progress_module.MaterializationCancelled):
            progress.report("persisting_entities", 20, 100)
    else:
        progress.report("persisting_entities", 20, 100)
    db_session.refresh(run)
    assert run.work_units_done == (900_000 if cancel_after_failure else 900_020)
    assert len(attempts) == 2


def test_native_callback_seeds_branch_run_without_inherited_branch_context(
    db_session, session_factory, project
):
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="resumed")
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        run = _queued_run(db_session, project, project_branch_id=branch.id)
        claim = claim_materialization_run(db_session, run_id=run.id)
        assert isinstance(claim, Claimed)
        run.work_units_done = 500_000
        db_session.add(run)
        db_session.commit()
        run_id = run.id
    progress = progress_module.MaterializationProgress(
        session_factory, run_id=run_id, lease_token=claim.lease_token
    )
    progress.report("persisting_entities", 5, 100)
    with project_branch_scope(branch.id):
        db_session.refresh(run)
        assert run.work_units_done == 500_005
