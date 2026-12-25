"""Shared lifecycle for background runs: lease, deadline, stall, recovery.

A run declares one :class:`~backend.core.runtime.contract.RunKind` and gets
five things it previously had to build itself, differently, per subsystem:

- a lease renewed by a timer, not by progress callbacks,
- a declared deadline, enforced by clearing the lease rather than by hoping a
  blocked worker reaches a checkpoint,
- a stall detector, so silence becomes a visible state instead of looking
  exactly like work,
- run-level progress that only moves when work moves,
- one recovery sweep that reclaims on evidence of death and never on silence.

Adoption, end to end, is: mix :class:`RunLeaseMixin` into the run table, add a
``stalled`` literal to its status vocabulary (and to every partial index built
on the active set), declare a ``RunKind``, add it to the scheduler's explicit
adopter tuple, and wrap the actor body in :func:`run_lease`.
"""

from backend.core.runtime.contract import (
    FAILURE_ABANDONED,
    FAILURE_ATTEMPT_CAP_EXCEEDED,
    FAILURE_DEADLINE_EXCEEDED,
    FAILURE_ERROR,
    FAILURE_INTERRUPTED,
    FAILURE_KINDS,
    InterruptedRunVerdict,
    RunKind,
    RunLeaseMixin,
    RunPhase,
    RunStatusVocabulary,
    active_status_predicate,
    deadline_breach_outcome,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.core.runtime.dispatch import requeue_and_reserve_dispatch, reserve_dispatch
from backend.core.runtime.fencing import lock_run_for_commit
from backend.core.runtime.health import RunHealth, run_health
from backend.core.runtime.heartbeat import (
    RunDeadlineExceeded,
    RunLeaseHandle,
    run_lease,
)
from backend.core.runtime.interruption import (
    handoff_interrupted_run,
    interruption_handoff_recorder,
)
from backend.core.runtime.lease import (
    Claimed,
    ClaimResult,
    Refused,
    RunLeaseLost,
    adopt_run,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    fenced_update,
    force_fail_run,
    refuse_claim,
    requeue_run,
)
from backend.core.runtime.progress import RunCancellationRequested, report_progress
from backend.core.runtime.recovery import (
    RunRecoveryOutcome,
    sweep_run_kind,
    sweep_runs,
)
from backend.core.runtime.scopes import recoverable_project_branch_scopes
from backend.core.runtime.sessions import apply_run_timeouts, bounded_session

__all__ = [
    "FAILURE_ABANDONED",
    "FAILURE_ATTEMPT_CAP_EXCEEDED",
    "FAILURE_DEADLINE_EXCEEDED",
    "FAILURE_ERROR",
    "FAILURE_INTERRUPTED",
    "FAILURE_KINDS",
    "ClaimResult",
    "Claimed",
    "InterruptedRunVerdict",
    "Refused",
    "RunDeadlineExceeded",
    "RunHealth",
    "RunKind",
    "RunCancellationRequested",
    "RunLeaseHandle",
    "RunLeaseLost",
    "RunLeaseMixin",
    "RunPhase",
    "RunRecoveryOutcome",
    "RunStatusVocabulary",
    "active_status_predicate",
    "adopt_run",
    "deadline_breach_outcome",
    "apply_run_timeouts",
    "bounded_session",
    "cancel_run",
    "claim_run",
    "complete_run",
    "fail_run",
    "fenced_update",
    "lock_run_for_commit",
    "force_fail_run",
    "handoff_interrupted_run",
    "interruption_handoff_recorder",
    "recoverable_project_branch_scopes",
    "refuse_claim",
    "requeue_and_reserve_dispatch",
    "report_progress",
    "requeue_run",
    "reserve_dispatch",
    "run_health",
    "run_dispatch_activity_index",
    "run_lease",
    "run_lease_activity_index",
    "sweep_run_kind",
    "sweep_runs",
]
