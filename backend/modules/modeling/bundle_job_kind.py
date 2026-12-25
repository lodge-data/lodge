"""Durability and recovery contract for model bundle jobs."""

from datetime import timedelta

from backend.core.runtime import RunKind
from backend.models.modeling.bundle_jobs import MODEL_BUNDLE_JOB_STATUSES, ModelBundleJob

#: Long enough to copy, inspect and store a bundle at the size cap over a slow
#: storage link; the job reports bytes as it goes, so a stuck one shows as stalled.
MODEL_BUNDLE_JOB_MAX_DURATION = timedelta(hours=2)


def bundle_job_actor():
    from backend.workers.model_bundle_jobs import run_model_bundle_job

    return run_model_bundle_job


def dispatch_bundle_job(*, run_id, project_branch_id) -> None:
    bundle_job_actor().send_with_options(
        args=(str(run_id),),
        kwargs={"project_branch_id": str(project_branch_id) if project_branch_id else None},
        access_principal=None,
    )


MODEL_BUNDLE_JOB_RUN_KIND = RunKind(
    name="model_bundle_job",
    model=ModelBundleJob,
    statuses=MODEL_BUNDLE_JOB_STATUSES,
    work_unit="byte",
    lease_ttl=timedelta(minutes=3),
    heartbeat_interval=timedelta(seconds=30),
    reclaim_grace=timedelta(minutes=3),
    stall_after=timedelta(minutes=10),
    queued_stall_after=timedelta(minutes=5),
    max_duration=MODEL_BUNDLE_JOB_MAX_DURATION,
    max_attempts=3,
    statement_timeout=timedelta(minutes=5),
    lock_timeout=timedelta(seconds=10),
    stage_field="phase",
    error_field="error",
    dispatch=dispatch_bundle_job,
    offer_actor=bundle_job_actor,
)

__all__ = [
    "MODEL_BUNDLE_JOB_MAX_DURATION",
    "MODEL_BUNDLE_JOB_RUN_KIND",
    "dispatch_bundle_job",
]
