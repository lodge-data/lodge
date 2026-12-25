"""Materialization interruption handoff preserves budgets and commit fences."""

from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.core.ops.tasks.system.run_recovery import run_scheduled_run_recovery
from backend.core.runtime import Claimed, RunLeaseLost, handoff_interrupted_run
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import (
    RUN_KIND,
    claim_materialization_run,
    complete_materialization_run,
)
from backend.tests.support.materialization_dispatch import dispatches as dispatches
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

pytestmark = pytest.mark.integration


def test_an_interrupted_attempt_hands_its_budget_back(
    db_session: Session, project: Project
) -> None:
    """A deploy-killed attempt requeues without consuming retry budget.

    Interrupts are recorded with failure_kind='interrupted' by guard_run; a
    deploy train used to burn one of the five attempts per roll and could
    exhaust a long run's budget without the run ever failing on its own.
    The max_duration deadline remains the hard bound.
    """

    from backend.core.runtime.contract import FAILURE_INTERRUPTED

    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    db_session.expire_all()
    run = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert run is not None
    attempts_before = run.attempt_count
    run.failure_kind = FAILURE_INTERRUPTED
    run.lease_expires_at = utcnow() - RUN_KIND.reclaim_grace - timedelta(minutes=1)
    db_session.add(run)
    db_session.commit()

    run_scheduled_run_recovery(db_session)
    db_session.commit()

    db_session.expire_all()
    requeued = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert requeued is not None
    assert requeued.status == "queued"
    assert requeued.attempt_count == attempts_before - 1
    assert requeued.failure_kind is None


def test_interrupt_before_first_checkpoint_is_recoverable_and_fenced(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
) -> None:
    run = _queued_run(db_session, project, suffix="-interrupt-before-checkpoint")
    worker_a = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(worker_a, Claimed)
    db_session.commit()

    handoff_interrupted_run(
        db_session,
        RUN_KIND,
        run.id,
        lease_token=worker_a.lease_token,
    )
    db_session.commit()
    db_session.refresh(run)
    assert run.status == "queued"
    assert run.lease_token is None
    assert run.attempt_count == 0
    assert run.dispatch_expires_at is None

    # The old worker cannot hand back twice or terminalize after its token was
    # cleared. Exactly-once refund keeps repeated shutdown handling harmless.
    with pytest.raises(RunLeaseLost):
        handoff_interrupted_run(
            db_session,
            RUN_KIND,
            run.id,
            lease_token=worker_a.lease_token,
        )
    with pytest.raises(RunLeaseLost):
        complete_materialization_run(
            db_session,
            run_id=run.id,
            lease_token=worker_a.lease_token,
            status="completed",
        )
    db_session.rollback()

    run_scheduled_run_recovery(db_session)
    assert dispatches == [{"run_id": str(run.id), "project_branch_id": None}]
    worker_b = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(worker_b, Claimed)
    assert worker_b.lease_token != worker_a.lease_token
    assert worker_b.attempt == 1


def test_interrupt_preserves_committed_resume_cursor_and_terminal_races(
    db_session: Session,
    project: Project,
) -> None:
    run = _queued_run(db_session, project, suffix="-interrupt-after-checkpoint")
    worker = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(worker, Claimed)
    db_session.add(
        TabularMaterializationRunCursor(
            run_id=run.id,
            rows_committed=10_000,
            batch_seq=1,
            stream_fingerprint="a" * 64,
            head_row_keys_checksum="b" * 64,
        )
    )
    db_session.commit()

    handoff_interrupted_run(
        db_session,
        RUN_KIND,
        run.id,
        lease_token=worker.lease_token,
    )
    db_session.commit()
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None
    assert cursor.rows_committed == 10_000

    replacement = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(replacement, Claimed)
    complete_materialization_run(
        db_session,
        run_id=run.id,
        lease_token=replacement.lease_token,
        status="completed",
    )
    db_session.commit()

    with pytest.raises(RunLeaseLost):
        handoff_interrupted_run(
            db_session,
            RUN_KIND,
            run.id,
            lease_token=replacement.lease_token,
        )
    db_session.rollback()
    db_session.refresh(run)
    assert run.status == "completed"

    cancelled_run = _queued_run(db_session, project, suffix="-interrupt-cancel-race")
    cancelled_worker = claim_materialization_run(db_session, run_id=cancelled_run.id)
    assert isinstance(cancelled_worker, Claimed)
    from backend.core.runtime import cancel_run as cancel_run_fenced

    cancel_run_fenced(
        db_session,
        RUN_KIND,
        cancelled_run.id,
        lease_token=cancelled_worker.lease_token,
        status="cancelled",
    )
    db_session.commit()
    with pytest.raises(RunLeaseLost):
        handoff_interrupted_run(
            db_session,
            RUN_KIND,
            cancelled_run.id,
            lease_token=cancelled_worker.lease_token,
        )
    db_session.rollback()
    db_session.refresh(cancelled_run)
    assert cancelled_run.status == "cancelled"
