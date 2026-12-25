"""Recovery stops redispatching a resolution run whose worker keeps dying."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.core.ops.tasks.system.entity_resolution_recovery import (
    run_scheduled_entity_resolution_recovery,
)
from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionRunLease,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    CRASH_LOOP_RECOVERY_REASON,
    MAX_UNCLEAN_EXECUTION_ATTEMPTS,
    claim_resolution_run,
    reserve_resolution_run_recovery,
)

pytestmark = pytest.mark.integration


def _running_run(session: Session, project: Project) -> EntityResolutionRun:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        version=1,
        enabled=True,
        strategy="deterministic_only",
    )
    session.add(contract)
    session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_QUEUED,
    )
    session.add(run)
    session.commit()
    return run


def _worker_dies(session: Session, run: EntityResolutionRun) -> None:
    """A worker claims the run, starts scoring, and is killed without a handoff."""

    reservation = None
    lease = session.get(EntityResolutionRunLease, run.id)
    if lease is not None:
        reservation = uuid.uuid4()
        assert reserve_resolution_run_recovery(
            session, run_id=run.id, reservation_token=reservation
        )
    assert (
        claim_resolution_run(
            session,
            run_id=run.id,
            lease_token=uuid.uuid4(),
            recovery_reservation_token=reservation,
        )
        is not None
    )
    run.status = RESOLUTION_RUN_RUNNING
    run.progress = {"stage": "scoring", "detail": {"pairs_scored": 499}}
    session.add(run)
    lease = session.get(EntityResolutionRunLease, run.id)
    assert lease is not None
    lease.expires_at = utcnow() - timedelta(seconds=1)
    session.add(lease)
    session.commit()


def _child(root: EntityResolutionRun) -> EntityResolutionRun:
    return EntityResolutionRun(
        tenant_id=root.tenant_id,
        project_id=root.project_id,
        project_branch_id=root.project_branch_id,
        contract_id=root.contract_id,
        contract_version=root.contract_version,
        entity_type_name=root.entity_type_name,
        status=RESOLUTION_RUN_RUNNING,
        metadata_json={"resolution_cycle": {"cycle_run_id": str(root.id)}},
    )


def test_crash_looping_run_fails_with_reason_instead_of_redispatching(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.workers.entity_resolution.enqueue_entity_resolution_run",
        lambda **kwargs: dispatched.append(kwargs["run_id"]),
    )
    run = _running_run(db_session, project)
    for _ in range(MAX_UNCLEAN_EXECUTION_ATTEMPTS):
        _worker_dies(db_session, run)
    child = _child(run)
    db_session.add(child)
    db_session.commit()

    run_scheduled_entity_resolution_recovery(db_session)

    db_session.refresh(run)
    db_session.refresh(child)
    assert dispatched == []
    assert run.status == RESOLUTION_RUN_FAILED
    assert run.completed_at is not None
    assert run.error_text is not None
    assert f"{MAX_UNCLEAN_EXECUTION_ATTEMPTS} times in a row" in run.error_text
    assert "last stage: scoring" in run.error_text
    detail = (run.progress or {})["detail"]
    assert detail["recovery_reason"] == CRASH_LOOP_RECOVERY_REASON
    assert detail["unclean_attempts"] == MAX_UNCLEAN_EXECUTION_ATTEMPTS
    assert detail["last_stage"] == "scoring"
    assert db_session.get(EntityResolutionRunLease, run.id) is None
    assert child.status == RESOLUTION_RUN_FAILED
    assert child.error_text == run.error_text
    assert (child.progress or {})["detail"]["execution_state"] == "failed"
    assert (child.progress or {})["detail"]["recovery_reason"] == CRASH_LOOP_RECOVERY_REASON

    # The failed run stays failed on later ticks.
    run_scheduled_entity_resolution_recovery(db_session)
    db_session.refresh(run)
    assert run.status == RESOLUTION_RUN_FAILED
    assert dispatched == []


def test_run_below_the_crash_limit_is_still_recovered(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.workers.entity_resolution.enqueue_entity_resolution_run",
        lambda **kwargs: dispatched.append(kwargs["run_id"]),
    )
    run = _running_run(db_session, project)
    for _ in range(MAX_UNCLEAN_EXECUTION_ATTEMPTS - 1):
        _worker_dies(db_session, run)

    run_scheduled_entity_resolution_recovery(db_session)

    db_session.refresh(run)
    assert dispatched == [run.id]
    assert run.status == RESOLUTION_RUN_QUEUED
    assert run.error_text is None
