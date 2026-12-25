"""The branch merge/delete run, declared against the shared run lifecycle.

Before this, a branch run's lease advanced only when the work loop called
``publish_progress`` back. ``branch_checks_with_conflicts`` and the blob-key
scan both run before the first callback, so on a large branch the lease died
during entirely legitimate work; the old sweep compensated by waiting a full
ten minutes past expiry before reclaiming, and even then it could put a second
worker on a merge the first one was still executing. The timer heartbeat in
:func:`backend.core.runtime.run_lease` removes the reason for both, so the
grace here is the plain ``reclaim_grace``.

Merge retries are phase-aware. Promotion commits once and stamps ``merged_at``;
an attempt that resumes beyond that boundary runs only the idempotent purge.
This lets the shared lifecycle reclaim a lost worker without replaying Main
writes or leaving a branch falsely marked merged with cleanup still pending.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlmodel import Session

from backend.core.runtime import RunKind, apply_run_timeouts
from backend.models.project_branches import BRANCH_RUN_STATUSES, ProjectBranchMergeRun


def _actor() -> Any:
    """The actor ``dispatch`` sends to and recovery reads pending offers of.

    Imported on use: the worker module imports back into this one.
    """

    from backend.workers.project_branches import run_project_branch_actor

    return run_project_branch_actor


def dispatch_branch_run(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None = None,
) -> None:
    """Offer a queued branch run; the worker claims its execution lease."""

    _actor().send(str(run_id))


BRANCH_RUN_KIND = RunKind(
    name="project_branch_run",
    model=ProjectBranchMergeRun,
    statuses=BRANCH_RUN_STATUSES,
    # Promoted resources, purged rows and dropped tables: everything the
    # run actually finished with. Not the coarse stage plan the UI's
    # progress bar draws, which lives in ``progress`` and cannot move
    # during the long stretches -- and it was those stretches that made a
    # wedged purge look identical to a working one.
    work_unit="record",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    # No batch of a branch run is allowed to stay silent this long. The
    # purge reports per DELETE batch and the merge per promoted resource,
    # so ten minutes of silence means something is waiting on a lock or a
    # socket rather than working.
    stall_after=timedelta(minutes=10),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    # Matches the actor's own 6h time limit. dramatiq's limit is a
    # last-resort thread kill that cannot fire inside libpq; this is the
    # bound that is actually enforced, by clearing the lease.
    max_duration=timedelta(hours=6),
    max_attempts=3,
    statement_timeout=timedelta(minutes=10),
    # A branch run is a destructive writer. Waiting forever on a lock
    # while holding every lock it already took is precisely what froze
    # every other writer in the app.
    lock_timeout=timedelta(seconds=10),
    dispatch=dispatch_branch_run,
    offer_actor=_actor,
    branch_scoped=True,
    # This table is branch *control*: the branch DML guard filters its
    # bulk writes on ``branch_id``, not ``project_branch_id``. Declaring
    # the wrong name would make every sweep statement match zero rows.
    branch_scope_field="branch_id",
    # Deliberately unset. A dead branch run that was asked to cancel is
    # exactly the run that must be picked up again: terminalizing it is
    # what releases the branch, and refusing to touch it is how a branch
    # ends up locked in ``cancelling`` with no worker and no way out.
    cancel_requested_field=None,
)


def apply_branch_run_timeouts(session: Session) -> None:
    """Bound this transaction's statements and lock waits.

    ``SET LOCAL`` reverts at COMMIT, and a merge commits several times (the
    promotion, then every purge batch), so this is called again after each
    one. Session-level ``SET`` would ride the pooled connection into unrelated
    work and put this run's tight ceiling on somebody else's query.
    """

    apply_run_timeouts(session, BRANCH_RUN_KIND)


__all__ = ["BRANCH_RUN_KIND", "apply_branch_run_timeouts", "dispatch_branch_run"]
