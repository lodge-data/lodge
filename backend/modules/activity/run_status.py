"""Run status words shared by the run history and the needs-attention summary.

Each run ledger spells its states a little differently. Grouping them here
keeps the history's status filter and the tasks badge counting the same runs.
"""

from __future__ import annotations

#: The run stopped short of its work and someone has to act.
FAILED_STATUSES = frozenset({"failed", "blocked", "stalled", "completed_with_errors"})
#: The run is parked on a person by design (a pause, an approval gate).
WAITING_STATUSES = frozenset({"paused", "awaiting_approval"})
#: The run finished. With failed items it still needs attention.
FINISHED_STATUSES = frozenset({"complete", "completed", "succeeded", "success"})

STATUS_GROUPS: dict[str, frozenset[str]] = {
    "active": frozenset({"pending", "queued", "running"}),
    "attention": FAILED_STATUSES | WAITING_STATUSES,
    "complete": FINISHED_STATUSES,
    "cancelled": frozenset({"cancelled", "skipped"}),
}


def finished_with_failures(status: str | None, failed_items: int) -> bool:
    return status in FINISHED_STATUSES and failed_items > 0


def latest_run_failed(status: str | None, failed_items: int = 0) -> bool:
    """Whether a source whose newest run ended this way needs someone to act.

    Waiting states are left out: a paused pipeline or a pending approval is
    not a failure, and the badge is for failures.
    """
    return status in FAILED_STATUSES or finished_with_failures(status, failed_items)
