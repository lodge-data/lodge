"""Shared runtime declaration for project tenant move jobs.

Separate from :mod:`backend.modules.projects.tenant_reassignment_runs` because
the dispatch function reaches the worker module, and the run's read model needs
the kind to compute health without importing the lifecycle helpers.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from backend.core.runtime import RunKind
from backend.models.projects.tenant_reassignment_runs import (
    TENANT_REASSIGNMENT_STATUSES,
    ProjectTenantReassignmentRun,
)


def _actor() -> Any:
    """The actor ``dispatch`` sends to and recovery reads pending offers of.

    Imported on use: the worker module imports back into this one.
    """

    from backend.workers.project_tenant_reassignment import run_project_tenant_reassignment_actor

    return run_project_tenant_reassignment_actor


def dispatch_tenant_reassignment_run(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Offer a queued move; the worker claims its execution lease.

    A move re-stamps rows across every branch of the project at once, so the
    selected branch is irrelevant to it and is deliberately not forwarded.
    """

    _actor().send(str(run_id))


TENANT_REASSIGNMENT_RUN_KIND = RunKind(
    name="project_tenant_reassignment",
    model=ProjectTenantReassignmentRun,
    statuses=TENANT_REASSIGNMENT_STATUSES,
    work_unit="table",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    # Progress is written between tables, so silence is bounded below by the
    # longest single statement, not by the worker's health: the stall window
    # has to clear ``statement_timeout`` or the exact case this job exists for
    # -- one long sequential scan -- reports stalled while it is working.
    # Measured basis: the largest table a move touches
    # (entity_timeseries_property_refs) can take minutes to scan, so 30m
    # clears the worst statement and 45m leaves the stall detector reporting
    # only genuine silence.
    stall_after=timedelta(minutes=45),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    max_duration=timedelta(hours=6),
    # One attempt. A move is a single transaction, so a failed attempt has
    # already rolled back, and re-running it automatically would put the same
    # full-table scans back on the database without an operator asking.
    max_attempts=1,
    statement_timeout=timedelta(minutes=30),
    lock_timeout=timedelta(seconds=10),
    # A move re-stamps every branch's rows in one pass: it belongs to the
    # project, not to a branch, and the run row carries no branch column.
    branch_scoped=False,
    dispatch=dispatch_tenant_reassignment_run,
    offer_actor=_actor,
)


__all__ = ["TENANT_REASSIGNMENT_RUN_KIND", "dispatch_tenant_reassignment_run"]
