"""Service-level-objective readouts.

Pure-function health derivation over the existing scheduled-task
registry + ``ScheduledTaskState`` rows. No new tables — the
scheduler already writes every signal we need.
"""

from backend.modules.slo.service import (
    STATUS_FAILING,
    STATUS_HEALTHY,
    STATUS_RUNNING,
    STATUS_STALE,
    STATUS_UNKNOWN,
    SloOverview,
    SloSummary,
    SloTask,
    compute_overview,
    compute_task_status,
)

__all__ = [
    "STATUS_FAILING",
    "STATUS_HEALTHY",
    "STATUS_RUNNING",
    "STATUS_STALE",
    "STATUS_UNKNOWN",
    "SloOverview",
    "SloSummary",
    "SloTask",
    "compute_overview",
    "compute_task_status",
]
