"""The shape of a periodic task, shared by every registry module.

``PeriodicTask`` and ``resolve_cron`` live here rather than in ``registry.py``
so a per-domain registry module can import them at module scope. Keeping them
in the aggregating module would force every domain module into a lazy import
of its own parent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Optional

from croniter import croniter
from sqlmodel import Session

logger = logging.getLogger(__name__)

TaskHandler = Callable[[Session], object]

#: Default Postgres ``statement_timeout`` the scheduler applies to every
#: transaction a task handler's session begins. Five minutes is far above any
#: task that is working as designed (the 1-minute tasks do bounded pages of
#: work; the slowest handlers walk a capped batch) and far below the point
#: where one task starves the shared tick: a single
#: long statement freezes every periodic task and connector sync for every
#: tenant, because the scheduler runs all tasks serially on one
#: session.
DEFAULT_STATEMENT_TIMEOUT_MS = 5 * 60 * 1000

#: Bound for the few tasks whose individual statements legitimately run for
#: many minutes (large unbatched deletes, whole-tenant dumps, inline
#: projection rebuilds). Still finite: an unbounded statement is what wedged
#: the scheduler, so even these must eventually give up.
LONG_RUNNING_STATEMENT_TIMEOUT_MS = 30 * 60 * 1000

#: How long a task without its own ``running_timeout`` may legitimately stay
#: ``running``. Past it the SLO page reports the task stale, the runtime
#: reconciles a row nobody finished, and the run's drain lease stops holding
#: deploys.
DEFAULT_RUNNING_TIMEOUT = timedelta(minutes=30)


@dataclass(frozen=True)
class PeriodicTask:
    """Static definition of a task the scheduler should run periodically."""

    name: str
    description: str
    cron: str
    handler: TaskHandler
    # Tasks can be disabled by setting enabled=False in the registry below,
    # or globally by setting LODGE_SCHEDULED_TASKS_ENABLED=false. Per-task
    # env-var overrides for cron strings are resolved at registry build time.
    enabled: bool = True
    # Per-task override for "how long can this task legitimately run
    # before we treat a ``running`` state row as a stuck/crashed
    # handler." ``None`` falls back to ``DEFAULT_RUNNING_TIMEOUT``.
    # backup_daily sets this to its pg_dump timeout plus 15 minutes. The
    # same window bounds the run's drain lease (how long it may hold a
    # deploy), the worker's time limit for a ``runs_on_worker`` run, and when
    # an unfinished ``queued`` or ``running`` row is reconciled as
    # interrupted; see ``running_window``.
    running_timeout: Optional[timedelta] = None
    # Postgres ``statement_timeout`` applied by the scheduler runtime to every
    # transaction the handler's session begins (see ``run_task``), so one slow
    # statement cannot wedge the shared scheduler tick. ``None`` opts out and
    # should be reserved for a task that must run an unbounded statement;
    # prefer ``LONG_RUNNING_STATEMENT_TIMEOUT_MS`` for a slow-but-finite one.
    # A handler that issues its own ``SET LOCAL statement_timeout`` overrides
    # this for that transaction.
    statement_timeout_ms: Optional[int] = DEFAULT_STATEMENT_TIMEOUT_MS
    # Run on a worker instead of inside the scheduler tick. The tick only
    # claims the slot (``claim_for_worker``) and enqueues the run; the worker
    # actor runs the handler under the same drain lease, statement bound, and
    # outcome recording. For a task that legitimately takes longer than a
    # tick budget: the scheduler runs every task, connector dispatch, and
    # pipeline nudge serially in one tick, so an inline pg_dump of a
    # large database would freeze all of them for every tenant.
    runs_on_worker: bool = False

    def running_window(self) -> timedelta:
        """How long one run of this task may legitimately stay ``running``."""
        return self.running_timeout or DEFAULT_RUNNING_TIMEOUT

    def __post_init__(self) -> None:
        if self.statement_timeout_ms is not None and self.statement_timeout_ms <= 0:
            raise ValueError(
                f"{self.name}: statement_timeout_ms must be positive or None, "
                f"got {self.statement_timeout_ms}"
            )


def resolve_cron(default: str, override: Optional[str]) -> str:
    """Return the operator-overridden cron expression if valid, else default.

    If the override is set but unparseable, log a warning and fall back
    to the default so a typo in .env never silently disables a task.
    """
    if not override:
        return default
    try:
        croniter(override)
    except Exception as exc:
        logger.warning(
            "Invalid cron override %r for scheduled task (falling back to %r): %s",
            override,
            default,
            exc,
        )
        return default
    return override


__all__ = [
    "DEFAULT_RUNNING_TIMEOUT",
    "DEFAULT_STATEMENT_TIMEOUT_MS",
    "LONG_RUNNING_STATEMENT_TIMEOUT_MS",
    "PeriodicTask",
    "TaskHandler",
    "resolve_cron",
]
