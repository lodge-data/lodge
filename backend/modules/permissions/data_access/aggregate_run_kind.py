"""Shared fencing, recovery, deadlines and cancellation for benchmark jobs."""

from datetime import timedelta

from backend.core.runtime import RunKind
from backend.models.operations.aggregate_jobs import AGGREGATE_JOB_STATUSES, AggregateJob


def aggregate_actor():
    from backend.workers.access_aggregates import run_access_aggregate

    return run_access_aggregate


def dispatch_aggregate(*, run_id, project_branch_id):
    aggregate_actor().send(str(run_id))


AGGREGATE_RUN_KIND = RunKind(
    name="access_aggregate",
    model=AggregateJob,
    statuses=AGGREGATE_JOB_STATUSES,
    work_unit="source",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=30),
    reclaim_grace=timedelta(minutes=5),
    stall_after=timedelta(minutes=10),
    queued_stall_after=timedelta(minutes=5),
    max_duration=timedelta(hours=2),
    max_attempts=3,
    statement_timeout=timedelta(minutes=5),
    lock_timeout=timedelta(seconds=5),
    branch_scoped=False,
    stage_field="phase",
    error_field="error_text",
    dispatch=dispatch_aggregate,
    offer_actor=aggregate_actor,
)
