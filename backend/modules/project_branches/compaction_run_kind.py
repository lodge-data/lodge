"""The Main compaction run, declared against the shared run lifecycle.

Separate from :mod:`compaction_runs` because the dispatch function reaches the
worker module, which imports the lifecycle helpers.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from backend.core.runtime import RunKind
from backend.models.project_main_members import (
    COMPACTION_RUN_STATUSES,
    ProjectMainCompactionRun,
)
from backend.modules.project_branches.compaction_member import INCOMPLETE


def _actor() -> Any:
    """The actor ``dispatch`` sends to and recovery reads pending offers of.

    Imported on use: the worker module imports back into this one.
    """

    from backend.workers.main_compaction import run_main_compaction_actor

    return run_main_compaction_actor


def dispatch_compaction_run(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None = None,
) -> None:
    """Offer a queued compaction run; the worker claims its lease. Always on Main."""

    _actor().send(str(run_id))


COMPACTION_RUN_KIND = RunKind(
    name="project_main_compaction",
    model=ProjectMainCompactionRun,
    statuses=COMPACTION_RUN_STATUSES,
    # Rows relabelled, the unit the ETA is computed in.
    work_unit="row",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    # A batch is a few seconds of work and a throttle sleep; the longest quiet
    # stretch is the lock-timeout backoff (under a minute) or one purge batch.
    stall_after=timedelta(minutes=15),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    # A run is a slice of the work: the cursors carry the position and the
    # scheduler queues the next slice, so no run needs to be long.
    max_duration=timedelta(hours=6),
    max_attempts=3,
    # Compaction is background cleanup (Main reads and writes no
    # longer depend on it), and every batch commits durably, so a run that
    # spends its whole 6h budget relabelling rows under heavy pacing has not
    # failed: it did exactly what a bounded slice is supposed to do, and the
    # scheduler tick (main_compaction_1m) queues the member's next slice
    # within a minute. Only a run that reached the deadline with zero rows
    # relabelled is a real, alertable failure.
    # Same status a normal completed slice uses (complete_compaction_run
    # in compaction_runs.py always writes "completed"), so a budget-exceeded
    # slice is indistinguishable in admission from any other slice that left
    # work for the next run.
    deadline_continues_status="completed",
    deadline_continues_progress_floor=0,
    deadline_continues_stage=INCOMPLETE,
    # work_units_done is seeded from the persistent per-table cursors at the
    # start of every slice, so it is cumulative for the member across every
    # past run, not this run's own contribution; without netting out the
    # value it held at claim time, a member whose earlier runs made progress
    # would make every later run -- including one that is genuinely stuck --
    # read as "made progress".
    progress_baseline_field="work_units_done_at_start",
    statement_timeout=timedelta(minutes=5),
    # Batches lower this to one second themselves; this bounds the
    # bookkeeping statements around them.
    lock_timeout=timedelta(seconds=5),
    # Main-only: the run row carries no branch column and the actor runs on Main.
    branch_scoped=False,
    dispatch=dispatch_compaction_run,
    offer_actor=_actor,
)


__all__ = ["COMPACTION_RUN_KIND", "dispatch_compaction_run"]
