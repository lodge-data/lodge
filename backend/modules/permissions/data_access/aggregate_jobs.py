"""Enqueue and control exact-version benchmark approval/publication jobs."""

from datetime import timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.project_branches.namespace import assert_main_branch_external_mutation
from backend.models.base import utcnow
from backend.models.operations.aggregate_jobs import (
    AGGREGATE_JOB_STATUSES,
    AggregateJob,
    AggregateJobRead,
)


def _authorize(session: Session, project_id: UUID, rule_id: UUID, actor_id: UUID) -> None:
    from backend.modules.permissions.data_access.configuration_writes import (
        authorize_configuration_write,
    )

    authorize_configuration_write(
        session, project_id, actor_id, operation="aggregates", targets=[str(rule_id)]
    )


def _enqueue(
    session: Session,
    project_id: UUID,
    rule_id: UUID,
    expected_version: int,
    actor_id: UUID,
    kind: Literal["approve", "release"],
) -> AggregateJobRead:
    from backend.modules.permissions.data_access.rule_store import RuleConflict, RuleNotFound

    assert_main_branch_external_mutation("benchmark approval and publication")
    _authorize(session, project_id, rule_id, actor_id)
    rule = session.execute(
        text(
            "SELECT r.tenant_id,r.current_version,r.enabled,v.approved_at,v.revoked_at "
            "FROM access_aggregate_rules r JOIN access_aggregate_rule_versions v "
            "ON v.rule_id=r.id AND v.version=r.current_version "
            "WHERE r.id=:r AND r.project_id=:p FOR UPDATE OF r"
        ),
        {"r": rule_id, "p": project_id},
    ).one_or_none()
    if rule is None:
        raise RuleNotFound("Benchmark not found")
    if rule.current_version != expected_version or not rule.enabled or rule.revoked_at is not None:
        raise RuleConflict("Reload the current enabled benchmark before starting a job")
    if kind == "release" and rule.approved_at is None:
        raise RuleConflict("Approve this benchmark version before publishing")
    if kind == "approve" and rule.approved_at is not None:
        raise RuleConflict("This benchmark version is already approved")
    active = session.exec(
        select(AggregateJob)
        .where(AggregateJob.rule_id == rule_id)
        .where(col(AggregateJob.status).in_(AGGREGATE_JOB_STATUSES.active))
    ).first()
    if active is not None:
        if active.kind != kind or active.version != expected_version:
            raise RuleConflict("Another job is already running for this benchmark")
        return AggregateJobRead.model_validate(active)
    job = AggregateJob(
        tenant_id=rule.tenant_id,
        project_id=project_id,
        rule_id=rule_id,
        version=expected_version,
        kind=kind,
        requested_by=actor_id,
        deadline_at=utcnow() + timedelta(hours=2),
    )
    session.add(job)
    session.flush()
    # The shared recovery tick offers committed queued rows to the worker.
    # No broker message can race an uncommitted request or vanish on rollback.
    return AggregateJobRead.model_validate(job)


def enqueue_approval(
    session: Session, project_id: UUID, rule_id: UUID, expected_version: int, actor_id: UUID
) -> AggregateJobRead:
    return _enqueue(session, project_id, rule_id, expected_version, actor_id, "approve")


def enqueue_release(
    session: Session, project_id: UUID, rule_id: UUID, expected_version: int, actor_id: UUID
) -> AggregateJobRead:
    return _enqueue(session, project_id, rule_id, expected_version, actor_id, "release")


def list_jobs(
    session: Session,
    project_id: UUID,
    rule_id: UUID,
    actor_id: UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[AggregateJobRead]:
    _authorize(session, project_id, rule_id, actor_id)
    if not 1 <= limit <= 200:
        raise ValueError("Choose between 1 and 200 jobs per page")
    if offset < 0:
        raise ValueError("Job offset cannot be negative")
    jobs = session.exec(
        select(AggregateJob)
        .where(AggregateJob.project_id == project_id, AggregateJob.rule_id == rule_id)
        .order_by(col(AggregateJob.created_at).desc(), col(AggregateJob.id).desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return [AggregateJobRead.model_validate(job) for job in jobs]


def count_jobs(session: Session, project_id: UUID, rule_id: UUID, actor_id: UUID) -> int:
    _authorize(session, project_id, rule_id, actor_id)
    return session.exec(
        select(func.count())
        .select_from(AggregateJob)
        .where(AggregateJob.project_id == project_id, AggregateJob.rule_id == rule_id)
    ).one()


def get_job(
    session: Session, project_id: UUID, rule_id: UUID, job_id: UUID, actor_id: UUID
) -> AggregateJobRead:
    return AggregateJobRead.model_validate(_get_job(session, project_id, rule_id, job_id, actor_id))


def _get_job(
    session: Session, project_id: UUID, rule_id: UUID, job_id: UUID, actor_id: UUID
) -> AggregateJob:
    from backend.modules.permissions.data_access.rule_store import RuleNotFound

    _authorize(session, project_id, rule_id, actor_id)
    job = session.exec(
        select(AggregateJob).where(
            AggregateJob.id == job_id,
            AggregateJob.project_id == project_id,
            AggregateJob.rule_id == rule_id,
        )
    ).one_or_none()
    if job is None:
        raise RuleNotFound("Benchmark job not found")
    return job


def cancel_job(
    session: Session, project_id: UUID, rule_id: UUID, job_id: UUID, actor_id: UUID
) -> AggregateJobRead:
    assert_main_branch_external_mutation("benchmark job cancellation")
    job = _get_job(session, project_id, rule_id, job_id, actor_id)
    if job.status in AGGREGATE_JOB_STATUSES.active:
        job.cancel_requested_at = job.cancel_requested_at or utcnow()
        if job.status == "queued":
            job.status = "cancelled"
            job.completed_at = utcnow()
            job.phase = "Cancelled"
        session.add(job)
        session.flush()
    return AggregateJobRead.model_validate(job)
