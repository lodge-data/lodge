"""Materialization under the shared run lifecycle.

The production shape these pin, in the operator's words: a run sat ``running``
with ``rows_processed = 0`` of 25,748 behind an expired lease, and a recovery
sweep that exists for exactly that case did not save it. Two separate bugs
live in that sentence:

- nothing could tell a working run from a wedged one, because "a process is
  alive" and "work is moving" were the same column;
- the sweep read silence as death, so it put a second worker on runs that
  were merely quiet.

Both are pinned here against the real materialization run kind rather than a
probe: the point is that this subsystem's timings, statuses and indexes are
wired to the shared lifecycle correctly, not that the lifecycle works.

Branch-scoped rows are created inside ``project_branch_scope``. A Main-scoped
read of them returns nothing, so a test that created them in Main could pass
on work that never happened.
"""

from __future__ import annotations

import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.core.ops.tasks.system.run_recovery import run_scheduled_run_recovery
from backend.core.runtime import (
    FAILURE_DEADLINE_EXCEEDED,
    Claimed,
    RunLeaseLost,
    claim_run,
    force_fail_run,
)
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import (
    RUN_KIND,
    STATUS_RUNNING,
    STATUS_STALLED,
    MaterializationProgress,
    claim_materialization_run,
    complete_materialization_run,
    enqueue_materialization_run,
    materialization_lease,
    materialization_run_health,
)
from backend.tests.support.materialization_dispatch import dispatches as dispatches

pytestmark = pytest.mark.integration

#: Fast enough that a test finishes in well under a second, slow enough that
#: the beat thread is not hammering one pooled connection.
BEAT = 0.05


def _table_and_mapping(
    session: Session,
    project: Project,
    *,
    project_branch_id: uuid.UUID | None = None,
    suffix: str = "",
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        display_name=f"Coach roster{suffix}",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "team_identity_key", "type": "TEXT"}],
        row_count=25_748,
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"roster{suffix}",
        schema_fingerprint=f"fixture{suffix or '-0'}",
        mapping_config={
            "entity_type": "basketball_team",
            "identity_columns": ["team_identity_key"],
        },
    )
    session.add(table)
    session.add(mapping)
    session.commit()
    return table, mapping


def _queued_run(
    session: Session,
    project: Project,
    *,
    project_branch_id: uuid.UUID | None = None,
    suffix: str = "",
) -> TabularOntologyMaterializationRun:
    table, mapping = _table_and_mapping(
        session, project, project_branch_id=project_branch_id, suffix=suffix
    )
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    session.commit()
    return run


def test_the_lease_survives_a_long_blocking_read(
    db_session: Session, session_factory, project: Project
) -> None:
    """Renewal must not depend on the projection reporting anything.

    ``reading_rows`` publishes 0 of 25,748 and then does one unbounded read.
    While renewal was driven by progress callbacks, that read starved the run's
    own lease and recovery handed the same run to a second worker.
    """

    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    db_session.refresh(run)
    claimed_heartbeat_at = run.heartbeat_at
    claimed_progress_at = run.progress_at

    with materialization_lease(
        run_id=run.id,
        lease_token=claim.lease_token,
        session_factory=session_factory,
        interval=BEAT,
    ) as lease:
        # Stands in for the unpaged read: one blocking call, no checkpoints.
        time.sleep(BEAT * 8)
        beats = lease.beats

    assert beats >= 2
    assert not lease.lease_lost.is_set()

    db_session.refresh(run)
    assert run.heartbeat_at > claimed_heartbeat_at
    # The liveness clock moved and the progress clock did not: this run is
    # alive AND not progressing, which used to be inexpressible.
    assert run.progress_at == claimed_progress_at


def test_force_failed_materialization_heartbeat_signals_lease_loss(
    db_session: Session, session_factory, project: Project
) -> None:
    run = _queued_run(db_session, project, suffix="-heartbeat-revoked")
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    assert force_fail_run(
        db_session,
        RUN_KIND,
        run.id,
        error="recovery revoked the lease",
        failure_kind=FAILURE_DEADLINE_EXCEEDED,
    )
    db_session.commit()

    with materialization_lease(
        run_id=run.id,
        lease_token=claim.lease_token,
        session_factory=session_factory,
        interval=BEAT,
    ) as lease:
        time.sleep(BEAT * 3)
        with pytest.raises(RunLeaseLost):
            lease.check()


def test_worker_declared_materialization_terminalization_is_a_clean_heartbeat_stop(
    db_session: Session, engine: Engine, project: Project
) -> None:
    run = _queued_run(db_session, project, suffix="-heartbeat-owned-terminal")
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    with materialization_lease(
        run_id=run.id,
        lease_token=claim.lease_token,
        # The production heartbeat owns a dedicated connection. Reusing the
        # foreground Session here would test unsupported cross-thread Session
        # access instead of terminalization ownership.
        session_factory=lambda: Session(engine),
        interval=BEAT,
    ) as lease:
        lease.prepare_terminalization()
        complete_materialization_run(
            db_session,
            run_id=run.id,
            lease_token=claim.lease_token,
            status="completed",
        )
        db_session.commit()
        time.sleep(BEAT * 3)
        assert not lease.lease_lost.is_set()


def test_a_silent_run_becomes_stalled_and_is_never_dispatched(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
) -> None:
    """Silence is made visible. It is never treated as death.

    This is the row stuck at zero. Its worker is alive and beating; nothing is
    moving. The sweep has to say so and then leave it alone, because putting a
    second worker on a live materialization is strictly worse than the stall.
    """

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"stall-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with branch_scope(branch.id):
        run = _queued_run(db_session, project, project_branch_id=branch.id)
        claim = claim_materialization_run(db_session, run_id=run.id)
        assert isinstance(claim, Claimed)
        db_session.commit()

        # A live lease, renewed a moment ago, over a progress clock that has
        # not moved for longer than the declared stall window.
        run.lease_expires_at = utcnow() + RUN_KIND.lease_ttl
        run.heartbeat_at = utcnow()
        run.progress_at = utcnow() - RUN_KIND.stall_after - timedelta(minutes=1)
        db_session.add(run)
        db_session.commit()
        run_id = run.id

    for _tick in range(5):
        run_scheduled_run_recovery(db_session)

    assert dispatches == [], "a stalled run must never be dispatched again"
    with branch_scope(branch.id):
        db_session.expire_all()
        stalled = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert stalled is not None
    assert stalled.status == STATUS_STALLED
    assert stalled.lease_token == claim.lease_token
    health = materialization_run_health(stalled)
    assert health.stalled
    assert health.work_unit == "row"


def test_recovery_leaves_a_healthy_run_alone(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
) -> None:
    """A run whose lease is live is nobody else's to take."""

    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    for _tick in range(3):
        run_scheduled_run_recovery(db_session)

    assert dispatches == []
    db_session.expire_all()
    still_running = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert still_running is not None
    assert still_running.status == STATUS_RUNNING
    assert still_running.attempt_count == 1


def test_a_stalled_run_still_blocks_a_second_materialization(
    db_session: Session, project: Project
) -> None:
    """``stalled`` has to be in the active-set predicate, or work doubles.

    The partial unique index is the single-flight guarantee. A new status
    literal missing from its predicate frees the slot, and two concurrent
    materializations of one mapping write the same graph rows twice.
    """

    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run.status = STATUS_STALLED
    db_session.add(run)
    db_session.commit()

    # The reuse rule sees it as in flight...
    reused = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    assert reused.id == run.id

    # ...and so does the database, which is the guarantee that holds when a
    # caller bypasses the reuse rule.
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint="fixture",
            status="queued",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_run_level_progress_does_not_fall_back_at_a_stage_boundary(
    db_session: Session, session_factory, project: Project
) -> None:
    """Each stage recounts the same rows from zero. The run must not.

    A progress bar that drops to 0% five times per run makes a stage
    transition indistinguishable from a restart, and a counter republished at
    the same value is not evidence that anything is happening.
    """

    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    progress = MaterializationProgress(
        session_factory,
        run_id=run.id,
        lease_token=claim.lease_token,
        clock=iter((0.0, 0.0, 6.0)).__next__,
    )
    progress.report("reading_rows", 25_748, 25_748)
    db_session.expire_all()
    after_read = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert after_read is not None
    assert after_read.work_units_done == 25_748
    assert after_read.active_stage_started_at is not None
    assert after_read.active_stage_heartbeat_at is not None
    reading_started_at = after_read.active_stage_started_at
    first_progress_at = after_read.progress_at

    # The next stage starts over at zero rows.
    progress.report("projecting_entities", 0, 25_748)
    db_session.expire_all()
    at_boundary = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert at_boundary is not None
    assert at_boundary.rows_processed == 0
    assert at_boundary.work_units_done == 25_748
    assert at_boundary.active_stage_started_at is not None
    assert at_boundary.active_stage_started_at >= reading_started_at
    # Zero new rows is not progress, so the clock does not move for it.
    assert at_boundary.progress_at == first_progress_at

    progress.report("projecting_entities", 4_000, 25_748)
    db_session.expire_all()
    moving = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert moving is not None
    assert moving.work_units_done == 29_748
    assert moving.progress_at > first_progress_at


def test_progress_returns_a_stalled_run_to_running(
    db_session: Session, session_factory, project: Project
) -> None:
    """Being flagged must not be a one-way door for work that is merely slow."""

    run = _queued_run(db_session, project)
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    run.status = STATUS_STALLED
    db_session.add(run)
    db_session.commit()

    progress = MaterializationProgress(
        session_factory, run_id=run.id, lease_token=claim.lease_token
    )
    progress.report("projecting_entities", 1_000, 25_748)

    db_session.expire_all()
    resumed = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert resumed is not None
    assert resumed.status == STATUS_RUNNING


def test_a_superseded_worker_cannot_stamp_the_run_complete(
    db_session: Session, project: Project
) -> None:
    """The terminal write is fenced, which four subsystems' were not.

    Worker A is reclaimed after its lease dies. When it finally reaches its
    own completion, it must abort rather than write ``completed`` over the run
    worker B is executing.
    """

    run = _queued_run(db_session, project)
    worker_a = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(worker_a, Claimed)
    db_session.commit()

    run.lease_expires_at = utcnow() - RUN_KIND.reclaim_grace - timedelta(minutes=1)
    db_session.add(run)
    db_session.commit()
    worker_b = claim_run(db_session, RUN_KIND, run.id)
    assert isinstance(worker_b, Claimed)
    db_session.commit()

    with pytest.raises(RunLeaseLost):
        complete_materialization_run(
            db_session,
            run_id=run.id,
            lease_token=worker_a.lease_token,
            status="completed",
        )
    db_session.rollback()

    db_session.expire_all()
    untouched = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert untouched is not None
    assert untouched.status == STATUS_RUNNING
    assert untouched.lease_token == worker_b.lease_token
