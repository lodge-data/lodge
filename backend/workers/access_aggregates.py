"""Fenced approval and publication of fixed-cohort shared benchmarks."""

from __future__ import annotations

import logging
from uuid import UUID

import dramatiq
from sqlmodel import Session

from backend.core.runtime import (
    Claimed,
    RunCancellationRequested,
    RunLeaseLost,
    apply_run_timeouts,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    lock_run_for_commit,
    report_progress,
    run_lease,
)
from backend.core.runtime.sessions import progress_session
from backend.models.operations.aggregate_jobs import AggregateJob
from backend.modules.permissions.data_access.aggregate_publication import (
    disclosure_key,
    persist_source_evidence,
    publish_result,
)
from backend.modules.permissions.data_access.aggregate_run_kind import AGGREGATE_RUN_KIND as KIND
from backend.modules.permissions.data_access.aggregate_sources import (
    collect_sources,
    validate_source_revisions,
)
from backend.workers.runtime import get_session

logger = logging.getLogger(__name__)


def _job(session: Session, identifier: UUID) -> AggregateJob:
    job = session.get(AggregateJob, identifier)
    if job is None:
        raise ValueError("Benchmark job no longer exists")
    return job


def execute_aggregate_job(identifier: UUID) -> None:
    from backend.core.project_branches.namespace import assert_main_branch_external_mutation
    from backend.modules.permissions.data_access.aggregate_authority import (
        approve_benchmark_from_evidence,
        authorize_benchmark_approval,
        authorize_benchmark_execution,
    )
    from backend.workers.access_context import require_system_access

    require_system_access()
    assert_main_branch_external_mutation("benchmark approval and publication")
    with get_session() as session:
        claim = claim_run(session, KIND, identifier)
        session.commit()
    if not isinstance(claim, Claimed):
        return
    with run_lease(KIND, identifier, lease_token=claim.lease_token) as lease:

        def checkpoint(done: int, total: int) -> None:
            lease.check()
            report_progress(
                KIND,
                identifier,
                lease_token=claim.lease_token,
                done=done,
                total=total,
                stage="Reviewing source data",
                values={"progress": int(80 * done / max(1, total))},
                session_factory=progress_session,
                cancel_requested_field="cancel_requested_at",
            )

        try:
            with get_session() as session:
                apply_run_timeouts(session, KIND)
                job = _job(session, identifier)
                if job.kind == "approve":
                    admitted = authorize_benchmark_approval(
                        session,
                        job.project_id,
                        job.rule_id,
                        job.version,
                        job.requested_by,
                    )
                else:
                    admitted = authorize_benchmark_execution(
                        session,
                        job.project_id,
                        job.rule_id,
                        job.version,
                        lock=False,
                    )
                secret = disclosure_key(session, admitted.definition.privacy.disclosurepolicy)
                session.commit()
                # Source acquisition is read-only. The final transaction locks
                # configuration first, then rechecks every immutable revision.
                collected = collect_sources(
                    session, job.project_id, admitted.definition, secret, checkpoint
                )
                session.rollback()
            checkpoint(len(admitted.definition.sources), len(admitted.definition.sources))
            with get_session() as session:
                apply_run_timeouts(session, KIND)
                job = _job(session, identifier)
                if job.kind == "approve":
                    current = authorize_benchmark_approval(
                        session,
                        job.project_id,
                        job.rule_id,
                        job.version,
                        job.requested_by,
                        lock=True,
                    )
                else:
                    current = authorize_benchmark_execution(
                        session,
                        job.project_id,
                        job.rule_id,
                        job.version,
                        source_evidence=collected.evidence,
                    )
                validate_source_revisions(
                    session, job.project_id, current.definition, collected.manifest
                )
                # The row lock linearizes cancellation and lease revocation
                # against approval/publication. Both win wholly or not at all.
                lock_run_for_commit(session, KIND, identifier, claim.lease_token)
                session.refresh(job)
                if job.cancel_requested_at is not None:
                    raise RunCancellationRequested("Benchmark job was cancelled")
                if job.kind == "approve":
                    approve_benchmark_from_evidence(
                        session,
                        job.project_id,
                        job.rule_id,
                        job.version,
                        job.requested_by,
                        source_evidence=collected.evidence,
                    )
                else:
                    publish_result(session, job, current, collected)
                persist_source_evidence(session, job, collected)
                lease.prepare_terminalization()
                complete_run(
                    session,
                    KIND,
                    identifier,
                    lease_token=claim.lease_token,
                    status="succeeded",
                    values={"phase": "Complete", "progress": 100},
                )
                session.commit()
        except RunLeaseLost:
            raise
        except RunCancellationRequested:
            lease.prepare_terminalization()
            with get_session() as session:
                cancel_run(
                    session,
                    KIND,
                    identifier,
                    lease_token=claim.lease_token,
                    status="cancelled",
                    values={"phase": "Cancelled"},
                )
                session.commit()
        except Exception as exc:
            # Source values and exact cohort sizes stay out of operator errors
            # and shared logs, including SQL exception parameter rendering.
            logger.error("Benchmark job %s failed (%s)", identifier, type(exc).__name__)
            lease.prepare_terminalization()
            with get_session() as session:
                fail_run(
                    session,
                    KIND,
                    identifier,
                    lease_token=claim.lease_token,
                    error=(
                        "The benchmark could not be approved or published. "
                        "Review its current source and disclosure policy."
                    ),
                    values={"phase": "Needs review"},
                )
                session.commit()


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=10_800_000)
def run_access_aggregate(job_id: str) -> None:
    execute_aggregate_job(UUID(job_id))
