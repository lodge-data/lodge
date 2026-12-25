"""Runtime state transitions for scheduled tasks."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Optional, cast

from croniter import croniter
from sqlalchemy import event
from sqlalchemy import select as sa_select
from sqlalchemy.exc import DBAPIError, InvalidRequestError
from sqlmodel import Session

from backend.core.observability.domain_metrics import observe_scheduled_task
from backend.core.ops.drain_lease import hold_drain_lease
from backend.core.ops.scheduled_tasks.base import DEFAULT_RUNNING_TIMEOUT
from backend.core.ops.scheduled_tasks.cancellation import ScheduledTaskCancelled
from backend.core.ops.scheduled_tasks.registry import PeriodicTask
from backend.models.operations.scheduled_task_states import ScheduledTaskState

logger = logging.getLogger(__name__)

#: A task slower than this logs a WARNING with its name and duration, so a
#: task drifting toward a scheduler-wide stall is visible before it becomes one.
SLOW_TASK_WARNING_SECONDS = 60.0

#: States of a run that has been claimed but has not recorded an outcome. A
#: row left in one of them past the task's running window has no live owner:
#: a ``queued`` row's worker message was lost, a ``running`` row's process died.
IN_FLIGHT_STATUSES = ("queued", "running", "cancelling")

#: SQLSTATE for ``query_canceled``, which is what ``statement_timeout`` raises.
_QUERY_CANCELED_SQLSTATE = "57014"


def apply_state_overrides(
    task: PeriodicTask,
    state: Optional[ScheduledTaskState],
) -> PeriodicTask:
    """Return the task definition with persisted operator overrides applied."""
    if state is None:
        return task
    cron = state.cron_override or task.cron
    enabled = task.enabled if state.enabled_override is None else state.enabled_override
    if cron == task.cron and enabled == task.enabled:
        return task
    return replace(task, cron=cron, enabled=enabled)


def compute_next_run(cron: str, after: datetime) -> datetime:
    """Return the first scheduled datetime strictly after `after`."""
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)
    it = croniter(cron, after)
    nxt = it.get_next(datetime)
    if nxt.tzinfo is None:
        nxt = nxt.replace(tzinfo=timezone.utc)
    return nxt


def is_due(state: Optional[ScheduledTaskState], now: datetime) -> bool:
    """Return True if a task should run on this tick."""
    if state is None:
        return True
    if state.next_run_at is None:
        return True
    return state.next_run_at <= now


def _is_statement_timeout(exc: BaseException) -> bool:
    """True when ``exc`` is Postgres cancelling a statement for exceeding its timeout."""
    if not isinstance(exc, DBAPIError):
        return False
    orig = exc.orig
    sqlstate = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    return sqlstate == _QUERY_CANCELED_SQLSTATE and "statement timeout" in str(orig)


@contextmanager
def _bounded_statements(session: Session, timeout_ms: Optional[int]) -> Iterator[None]:
    """Bound every statement the handler runs on ``session`` to ``timeout_ms``.

    ``SET LOCAL`` dies with its transaction, and handlers commit mid-run (the
    backup releases its connection before pg_dump; most sweeps commit per
    project). So the bound is re-applied on every transaction the session
    begins, plus the one already open now. On exit the open transaction is
    returned to the connection default so the runtime's own state writes are
    not held to the task's bound.
    """
    if timeout_ms is None:
        yield
        return

    set_bound = f"SET LOCAL statement_timeout = {int(timeout_ms)}"

    def _apply(_session: Any, _transaction: Any, connection: Any) -> None:
        connection.exec_driver_sql(set_bound)

    event.listen(session, "after_begin", _apply)
    try:
        if session.in_transaction():
            # Via the connection, not ``session.execute``: that would autoflush
            # whatever the claim left pending before the handler starts.
            session.connection().exec_driver_sql(set_bound)
        yield
    finally:
        event.remove(session, "after_begin", _apply)
        _release_bound(session)


def _release_bound(session: Session) -> None:
    if not session.in_transaction():
        return
    try:
        session.connection().exec_driver_sql("SET LOCAL statement_timeout TO DEFAULT")
    except (DBAPIError, InvalidRequestError):
        # The handler left the transaction aborted (a DB error it raised or
        # swallowed) or the session needing a rollback. Nothing in that state
        # can commit, so discard it and let the runtime's writes start clean.
        session.rollback()


def _failure_message(task: PeriodicTask, exc: Exception) -> str:
    if _is_statement_timeout(exc):
        first_line = str(cast(DBAPIError, exc).orig).strip().splitlines()[0]
        return (
            f"Statement timeout: a query in this task ran past its "
            f"{task.statement_timeout_ms}ms Postgres statement bound "
            f"(statement_timeout_ms) and was cancelled; its transaction was "
            f"rolled back. {first_line}"
        )[:2000]
    return str(exc)[:2000]


def _lock_state(session: Session, task_name: str) -> Optional[ScheduledTaskState]:
    """Lock the task's state row, or return None when it is missing or locked."""
    lock_stmt = (
        sa_select(ScheduledTaskState)
        .where(cast(Any, ScheduledTaskState).task_name == task_name)
        .with_for_update(skip_locked=True)
    )
    return session.execute(lock_stmt).scalars().first()


def run_task(
    session: Session,
    task: PeriodicTask,
    *,
    now: Optional[datetime] = None,
) -> ScheduledTaskState:
    """Run a single task, updating its state row."""
    current = now or datetime.now(timezone.utc)
    state = _lock_state(session, task.name)
    if state is None:
        state = ScheduledTaskState(task_name=task.name)
    return _execute_locked(session, task, state, current)


def claim_for_worker(
    session: Session,
    task: PeriodicTask,
    *,
    now: Optional[datetime] = None,
) -> Optional[ScheduledTaskState]:
    """Claim a due task's slot and mark it ``queued`` for a worker to run.

    For a ``runs_on_worker`` task the scheduler tick only claims; the worker
    actor runs it through ``run_claimed_task``. The claim advances
    ``next_run_at`` in the same commit, so the next tick does not claim the
    slot again whatever happens to the message. Its ``last_run_at`` is the
    claim token the message carries: a delivery whose token no longer matches
    a ``queued`` row (already started, finished, cancelled, or reconciled) is
    a redelivery and does nothing.

    Returns the queued state, or None when this tick must not dispatch: the
    row is locked by another scheduler, or an earlier run is still in flight.
    An in-flight run skips this occurrence (``next_run_at`` still advances),
    because two concurrent runs of a nightly dump are the failure this exists
    to prevent. ``reconcile_interrupted_runs`` closes an in-flight row whose
    owner died, so a skip lasts at most one running window.
    """
    current = now or datetime.now(timezone.utc)
    state = _lock_state(session, task.name)
    if state is None:
        existing = session.get(ScheduledTaskState, task.name)
        if existing is not None:
            # Locked by a concurrent claimer; it owns this slot.
            session.rollback()
            return None
        state = ScheduledTaskState(task_name=task.name)

    next_run_at = compute_next_run(task.cron, current)
    if state.last_status in IN_FLIGHT_STATUSES:
        logger.warning(
            "Scheduled task %s is due but a run is still %s (since %s); skipping "
            "this occurrence, next run %s",
            task.name,
            state.last_status,
            state.last_run_at,
            next_run_at.isoformat(),
        )
        state.next_run_at = next_run_at
        session.add(state)
        session.commit()
        return None

    mark_queued(state, current, next_run_at)
    session.add(state)
    session.commit()
    session.refresh(state)
    observe_scheduled_task(task.name, outcome="queued", duration_seconds=0)
    return state


def mark_queued(
    state: ScheduledTaskState, claimed_at: datetime, next_run_at: Optional[datetime]
) -> None:
    """Write a claim: the row is ``queued`` and ``claimed_at`` is its token.

    Shared by the scheduler tick and the admin "run now" endpoint, so both
    claims have the same shape and ``run_claimed_task`` can check either.
    """
    state.last_status = "queued"
    state.last_error = None
    state.last_run_at = claimed_at
    state.last_duration_ms = None
    state.progress_phase = "queued"
    state.progress_message = "Waiting for a worker to start this task."
    state.progress_current = None
    state.progress_total = None
    state.progress_updated_at = claimed_at
    state.cancel_requested_at = None
    state.next_run_at = next_run_at


def claim_token(state: ScheduledTaskState) -> str:
    """The token a worker message carries to identify the claim it serves."""
    claimed_at = ensure_aware(state.last_run_at)
    if claimed_at is None:
        raise ValueError(f"{state.task_name}: a queued claim has no last_run_at")
    return claimed_at.isoformat()


def record_failure(session: Session, task_name: str, message: str) -> None:
    """Record a run that failed outside a handler (it never started) and alert.

    Used when a claimed run's worker message could not be sent or names a
    task that is no longer registered. Rolls back first: the caller's
    transaction may be the one that failed.
    """
    session.rollback()
    message = message[:2000]
    state = session.get(ScheduledTaskState, task_name)
    if state is None:
        state = ScheduledTaskState(task_name=task_name)
    state.last_status = "failure"
    state.last_error = message
    state.progress_phase = "failed"
    state.progress_message = message
    state.progress_updated_at = datetime.now(timezone.utc)
    session.add(state)
    session.commit()
    observe_scheduled_task(task_name, outcome="failure", duration_seconds=0)
    try:
        _fire_task_failure_alert(session, task_name, message)
    except Exception:
        session.rollback()
        logger.exception("Failure alert for %s failed to dispatch", task_name)


def run_claimed_task(
    session: Session,
    task: PeriodicTask,
    token: str,
) -> Optional[ScheduledTaskState]:
    """Run a task a worker message was dispatched for, at most once per claim.

    Dramatiq redelivers an unacknowledged message when the worker holding it
    dies (a deploy SIGKILL mid-dump), and ``max_retries=0`` does not stop
    that. The claim check runs under the row lock in the same transaction
    that flips the row to ``running``, so a redelivery finds ``running`` (or a
    final status) and returns None instead of starting a second dump.
    """
    state = _lock_state(session, task.name)
    if state is None or state.last_status != "queued" or claim_token(state) != token:
        logger.warning(
            "Scheduled task %s: message for claim %s is stale (row is %s at %s); not running it",
            task.name,
            token,
            state.last_status if state else "locked or missing",
            state.last_run_at if state else None,
        )
        session.rollback()
        return None
    return _execute_locked(session, task, state, datetime.now(timezone.utc))


def _execute_locked(
    session: Session,
    task: PeriodicTask,
    state: ScheduledTaskState,
    current: datetime,
) -> ScheduledTaskState:
    """Run ``task`` against its locked state row and record the outcome."""
    if state.cancel_requested_at is not None and state.last_status in {"queued", "cancelling"}:
        state.last_status = "cancelled"
        state.last_error = None
        state.last_run_at = current
        state.last_duration_ms = 0
        state.progress_phase = "cancelled"
        state.progress_message = "Task was cancelled before a worker started."
        state.progress_current = None
        state.progress_total = None
        state.progress_updated_at = current
        state.next_run_at = compute_next_run(task.cron, current)
        session.add(state)
        session.commit()
        session.refresh(state)
        observe_scheduled_task(task.name, outcome="cancelled", duration_seconds=0)
        return state

    state.last_status = "running"
    state.last_error = None
    state.progress_phase = "running"
    state.progress_message = "Worker started this task."
    state.progress_current = None
    state.progress_total = None
    state.progress_updated_at = current
    state.cancel_requested_at = None
    # The start of this run, not the previous one: the SLO wedge and
    # ``reconcile_interrupted_runs`` both measure a ``running`` row from here.
    state.last_run_at = current
    # Claim the slot now, not when the handler returns. The FOR UPDATE lock
    # taken above lasts only until the next commit, and a long handler is
    # expected to commit mid-run (the backup releases its connection before a
    # pg_dump that can take half an hour). So between here and the end of the
    # handler, next_run_at is the only thing standing between a restart and a
    # duplicate run -- and it used to still point at the slot already being
    # served. Every container converge during a nightly backup therefore
    # started a second full dump: 09-19 and 09-20 each produced two ~13 GB
    # files minutes apart, which is most of why the volume filled.
    #
    # Advancing on start means a task killed mid-run waits for its next cron
    # slot instead of re-firing immediately. For anything on a schedule that
    # is the safer default: a skipped occurrence is visible and bounded, a
    # re-run loop is neither.
    state.next_run_at = compute_next_run(task.cron, current)
    session.add(state)
    session.commit()
    session.refresh(state)

    started = time.monotonic()
    try:
        # A deploy restart kills whatever this process is running. The lease
        # names this container, so the deploy holds back only the service
        # running the task (scheduler, or worker for a manual run) until the
        # task ends or its running window passes. Without it the nightly
        # pg_dump died on every night with a deploy.
        with (
            hold_drain_lease(
                "scheduled-task",
                label=f"task={task.name}",
                max_seconds=task.running_window().total_seconds(),
            ),
            _bounded_statements(session, task.statement_timeout_ms),
        ):
            task.handler(session)
        state.last_status = "success"
        state.last_error = None
        state.progress_phase = "complete"
        state.progress_message = "Task completed successfully."
    except ScheduledTaskCancelled as exc:
        logger.info("Scheduled task %s cancelled: %s", task.name, exc)
        state.last_status = "cancelled"
        state.last_error = None
        state.progress_phase = "cancelled"
        state.progress_message = str(exc)[:2048] or "Task cancelled."
    except Exception as exc:
        logger.exception("Scheduled task %s failed", task.name)
        if isinstance(exc, DBAPIError) or not session.is_active:
            # A failed statement aborts the Postgres transaction, and the
            # status write below could not commit inside it (nor could the
            # next task's). Rolling back also expires ``state``; the
            # assignments below repopulate what is written.
            session.rollback()
        state.last_status = "failure"
        state.last_error = _failure_message(task, exc)
        state.progress_phase = "failed"
        state.progress_message = state.last_error

    duration = time.monotonic() - started
    if duration >= SLOW_TASK_WARNING_SECONDS:
        logger.warning(
            "Scheduled task %s was slow: %.1fs (warning threshold %.0fs). The scheduler "
            "runs tasks serially, so a slow task delays every task after it.",
            task.name,
            duration,
            SLOW_TASK_WARNING_SECONDS,
        )
    state.last_run_at = current
    state.last_duration_ms = int(duration * 1000)
    # Same ``current`` as the claim above, so this recomputes the same instant;
    # it is kept so the row is still correct if the claim was skipped.
    state.next_run_at = compute_next_run(task.cron, current)
    state.progress_updated_at = datetime.now(timezone.utc)
    session.add(state)
    outcome_snapshot = state.last_status or "unknown"
    error_snapshot = state.last_error
    try:
        session.commit()
        session.refresh(state)
    finally:
        observe_scheduled_task(
            task.name,
            outcome=outcome_snapshot,
            duration_seconds=duration,
        )
    if outcome_snapshot == "failure":
        try:
            _fire_task_failure_alert(session, task.name, error_snapshot)
        except Exception:  # pragma: no cover - defensive
            logger.exception(
                "Scheduled task %s failure alert dispatch raised; "
                "suppressing to keep the scheduler running",
                task.name,
            )
    return state


def ensure_aware(value: Optional[datetime]) -> Optional[datetime]:
    """Treat a naive DB-read timestamp as UTC so it compares with aware ones."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def last_progress_at(state: ScheduledTaskState) -> Optional[datetime]:
    """The last sign of life of an in-flight run.

    A run's running window is measured from here, by the SLO page and by
    ``reconcile_interrupted_runs`` alike.
    """
    return ensure_aware(state.progress_updated_at) or ensure_aware(state.last_run_at)


def reconcile_interrupted_runs(
    session: Session,
    registry: Iterable[PeriodicTask],
    *,
    now: Optional[datetime] = None,
) -> list[str]:
    """Close out runs whose process died before recording an outcome.

    ``run_task`` writes the outcome after the handler returns, so a SIGKILL
    (deploy restart, OOM, host reboot) leaves the row ``running`` forever:
    the admin page shows a backup in progress that died hours ago, and the
    failure never alerts. A row still in flight past its task's running
    window, measured from its last recorded progress, is marked ``failure``
    and alerted (``cancelled`` when a cancel was pending). Nothing is re-run:
    ``next_run_at`` was advanced when the run was claimed. A run that is in
    fact still alive overwrites this with its real outcome when it finishes.
    A ``queued`` row past its window was never started (its worker message
    was lost); it is closed the same way, and a late delivery of that
    message is then stale and does not run. Returns the reconciled task names.
    """
    current = now or datetime.now(timezone.utc)
    tasks = {task.name: task for task in registry}
    rows = (
        session.execute(
            sa_select(ScheduledTaskState)
            .where(cast(Any, ScheduledTaskState).last_status.in_(IN_FLIGHT_STATUSES))
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    failed: list[tuple[str, str]] = []
    reconciled: list[str] = []
    for state in rows:
        task = tasks.get(state.task_name)
        # An unregistered task (renamed or removed) has nothing left to run it.
        window = task.running_window() if task else DEFAULT_RUNNING_TIMEOUT
        last_seen = last_progress_at(state)
        if last_seen is not None and current - last_seen < window:
            continue
        if state.last_status == "queued":
            reason = "No worker started it: its queue message was lost or never consumed."
        else:
            reason = (
                "The process running it stopped (deploy restart, OOM, crash, or the "
                "worker's time limit) before the task finished."
            )
        message = (
            f"Interrupted: no outcome was recorded within the task's "
            f"{int(window.total_seconds() // 60)}-minute running window"
            f"{f' (last progress {last_seen.isoformat()})' if last_seen else ''}. {reason}"
        )
        if state.last_status == "cancelling":
            state.last_status = "cancelled"
            state.last_error = None
            state.progress_phase = "cancelled"
        else:
            state.last_status = "failure"
            state.last_error = message
            state.progress_phase = "failed"
            failed.append((state.task_name, message))
        state.progress_message = message
        state.progress_updated_at = current
        session.add(state)
        reconciled.append(state.task_name)
        logger.warning("Scheduled task %s reconciled as interrupted: %s", state.task_name, message)
    if not reconciled:
        # Release the row locks without an empty commit on every tick.
        session.rollback()
        return reconciled
    session.commit()
    for task_name, message in failed:
        try:
            _fire_task_failure_alert(session, task_name, message)
        except Exception:
            session.rollback()
            logger.exception("Interrupted-run alert for %s failed to dispatch", task_name)
    return reconciled


def _fire_task_failure_alert(session: Session, task_name: str, error: Optional[str]) -> None:
    """Build and dispatch a scheduled-task failure alert."""
    from backend.modules.alerting import (
        compute_fingerprint,
        dispatch_alert,
    )
    from backend.modules.alerting.http_poster import default_poster
    from backend.modules.alerting.service import SEVERITY_CRITICAL

    fingerprint = compute_fingerprint(task_name, error)
    dispatch_alert(
        session,
        severity=SEVERITY_CRITICAL,
        title=f"Scheduled task failed: {task_name}",
        message=(error or "unknown error")[:500],
        fingerprint=fingerprint,
        poster=default_poster(),
        details={"task_name": task_name},
    )
    session.commit()
