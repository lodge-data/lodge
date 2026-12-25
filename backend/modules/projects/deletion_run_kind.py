"""Project deletion uses the shared leased worker lifecycle and recovery sweep."""

from datetime import timedelta

from backend.core.runtime import RunKind
from backend.models.operations.project_deletions import DELETION_STATUSES, ProjectDeletion


def deletion_actor():
    from backend.workers.operations.project_deletions import run_project_deletion

    return run_project_deletion


def dispatch_deletion_run(*, run_id, project_branch_id):
    deletion_actor().send(str(run_id))


DELETION_RUN_KIND = RunKind(
    name="project_deletion",
    model=ProjectDeletion,
    statuses=DELETION_STATUSES,
    work_unit="file",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    stall_after=timedelta(minutes=45),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    max_duration=timedelta(hours=2),
    max_attempts=1,
    statement_timeout=timedelta(minutes=30),
    lock_timeout=timedelta(seconds=5),
    branch_scoped=False,
    stage_field="phase",
    error_field="error_text",
    dispatch=dispatch_deletion_run,
    offer_actor=deletion_actor,
)
