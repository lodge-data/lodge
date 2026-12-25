"""Terminal fencing, progress, and branch scope for mapping purge runs."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.runtime.lease import Claimed, RunLeaseLost
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology_purge import TabularOntologyMappingPurgeRun
from backend.modules.ontology.tabular_mapping.purge_runs import (
    MAPPING_PURGE_RUN_KIND,
    PREVIEW_STAGES,
    PURGE_STAGES,
    claim_mapping_purge_run,
    complete_mapping_purge_run,
    enqueue_mapping_purge_run,
    record_mapping_purge_progress,
    stage_units,
)
from backend.tests.unit.network.test_tabular_mapping_purge_lifecycle import (
    _purge_run,
    _retired_mapping,
)

pytestmark = pytest.mark.integration


def test_a_superseded_worker_cannot_stamp_completed_over_the_run(
    db_session: Session, project: Project
) -> None:
    """Invariant F1 on the terminal write, which is where it was missing."""

    run = _purge_run(db_session, project)
    worker_a = claim_mapping_purge_run(db_session, run_id=run.id)
    db_session.commit()
    assert isinstance(worker_a, Claimed)

    run.lease_expires_at = utcnow() - MAPPING_PURGE_RUN_KIND.reclaim_grace * 2
    db_session.add(run)
    db_session.commit()
    worker_b = claim_mapping_purge_run(db_session, run_id=run.id)
    db_session.commit()
    assert isinstance(worker_b, Claimed)

    with pytest.raises(RunLeaseLost):
        complete_mapping_purge_run(
            db_session,
            run_id=run.id,
            lease_token=worker_a.lease_token,
            counts={"entities_archived": 3},
            dry_run=False,
        )
    db_session.rollback()

    db_session.refresh(run)
    assert run.status == "running"
    assert run.lease_token == worker_b.lease_token


def test_progress_advances_per_stage_and_a_repeated_stage_is_not_progress(
    db_session: Session, project: Project, session_factory
) -> None:
    """The frozen counter is what made a wedged purge look healthy.

    ``stats.to_payload()`` is computed once and republished by every later
    call, so counts cannot be the progress signal. Stages advance; repeating
    one does not.
    """

    run = _purge_run(db_session, project)
    claim = claim_mapping_purge_run(db_session, run_id=run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)

    record_mapping_purge_progress(
        run_id=run.id,
        lease_token=claim.lease_token,
        stage="deleting_provenance",
        dry_run=False,
        counts={"entities_archived": 7},
        session_factory=session_factory,
    )
    db_session.expire_all()
    run = db_session.get(TabularOntologyMappingPurgeRun, run.id)
    assert run is not None
    assert run.work_units_done == stage_units("deleting_provenance", dry_run=False)
    assert run.work_units_total == len(PURGE_STAGES)
    advanced_at = run.progress_at

    record_mapping_purge_progress(
        run_id=run.id,
        lease_token=claim.lease_token,
        stage="deleting_provenance",
        dry_run=False,
        counts={"entities_archived": 7},
        session_factory=session_factory,
    )
    db_session.expire_all()
    run = db_session.get(TabularOntologyMappingPurgeRun, run.id)
    assert run is not None
    assert run.progress_at == advanced_at


def test_a_stalled_purge_still_blocks_a_second_purge_of_the_same_mapping(
    db_session: Session, project: Project
) -> None:
    """The migration trap: ``stalled`` missing from the active set frees the gate."""

    mapping = _retired_mapping(db_session, project)
    first = enqueue_mapping_purge_run(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=True,
    )
    db_session.commit()

    first.status = "stalled"
    db_session.add(first)
    db_session.commit()

    second = enqueue_mapping_purge_run(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=True,
    )
    assert second.id == first.id


def test_enqueue_stamps_the_declared_deadline_and_the_step_denominator(
    db_session: Session, project: Project
) -> None:
    """There is no purge without a ceiling, and none with an unknown total."""

    mapping = _retired_mapping(db_session, project, name="Rosters")
    run = enqueue_mapping_purge_run(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        dry_run=True,
    )
    db_session.commit()
    db_session.refresh(run)

    assert run.deadline_at is not None
    remaining = run.deadline_at - utcnow()
    assert remaining <= MAPPING_PURGE_RUN_KIND.max_duration
    assert remaining > MAPPING_PURGE_RUN_KIND.max_duration - MAPPING_PURGE_RUN_KIND.lease_ttl
    # A preview reports fewer stages than a destructive purge, so the
    # denominator is per mode rather than one constant.
    assert run.work_units_total == len(PREVIEW_STAGES)
    assert run.work_units_total != len(PURGE_STAGES)


def test_a_branch_scoped_purge_is_invisible_from_main(
    db_session: Session, project: Project
) -> None:
    """Guards the fixtures above: a Main read of a branch row returns nothing.

    Without this, a branch-scoped test could pass on a row that was never
    written into the branch at all.
    """

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"purge-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        run = _purge_run(db_session, project, project_branch_id=branch.id)
        assert (
            db_session.exec(
                select(TabularOntologyMappingPurgeRun).where(
                    col(TabularOntologyMappingPurgeRun.id) == run.id
                )
            ).first()
            is not None
        )

    assert (
        db_session.exec(
            select(TabularOntologyMappingPurgeRun).where(
                col(TabularOntologyMappingPurgeRun.id) == run.id
            )
        ).first()
        is None
    )
