"""Bounded recovery for every explicitly adopted durable run kind.

Broker delivery and execution ownership are separate states. Recovery only
reserves and sends queued work; the actor claim creates the execution lease
and consumes an attempt. Every candidate is locked with SKIP LOCKED under a
small global budget so recovery itself cannot become the blocking job.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, cast

from sqlalchemy import func, text, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_write_fence import settles_branch_runs
from backend.core.runtime import dispatch
from backend.core.runtime.contract import (
    FAILURE_ATTEMPT_CAP_EXCEEDED,
    FAILURE_INTERRUPTED,
    RunKind,
    deadline_breach_outcome,
    run_column,
)
from backend.core.runtime.dispatch import (
    defer_blocked_dispatch,
    requeue_and_reserve_dispatch,
    reserve_dispatch,
)
from backend.core.runtime.lease import force_fail_run
from backend.core.runtime.metrics import (
    record_attempt_cap_failures,
    record_deadline_continued,
    record_deadline_failures,
    record_interrupted_failures,
    record_phase_counts,
    record_recovery_dispatches,
    record_recovery_offers_pending,
    record_recovery_truncated,
    record_recovery_turns,
    record_stalls,
)
from backend.core.runtime.pending_offers import PendingOfferScan
from backend.models.base import utcnow

logger = logging.getLogger(__name__)

_RECOVERY_STATEMENT_TIMEOUT_MS = 5_000
_RECOVERY_LOCK_TIMEOUT_MS = 1_000


@dataclass
class RunRecoveryOutcome:
    kind: str
    deadline_failures: int = 0
    #: Deadline breaches the kind's own policy ended without a failure: the
    #: run made progress, so the sweep terminalized it with the kind's
    #: declared ``deadline_continues_status`` instead of failing it. Zero for
    #: every kind that has not opted into that policy.
    deadline_continued: int = 0
    attempt_cap_failures: int = 0
    #: Dead runs the kind's ``interrupted_run_verdict`` failed rather than
    #: replayed, each with the kind's own reason.
    interrupted_failures: int = 0
    stalled: int = 0
    unstalled: int = 0
    dispatched: int = 0
    #: The part of ``dispatched`` sent to runs that had been refused admission
    #: and were waiting their turn. The rest were offered to a free slot and
    #: never claimed, which is what the unclaimed-run alert reads.
    turns: int = 0
    #: Expired reservations renewed without a send: the previous offer was
    #: still queued, delayed or held by a worker.
    offers_pending: int = 0
    dispatch_failures: int = 0
    scope_failures: int = 0
    truncated: bool = False

    @property
    def actions(self) -> int:
        return (
            self.deadline_failures
            + self.deadline_continued
            + self.attempt_cap_failures
            + self.interrupted_failures
            + self.stalled
            + self.unstalled
            + self.dispatched
        )


def _apply_recovery_timeouts(session: Session) -> None:
    session.execute(text(f"SET LOCAL statement_timeout = '{_RECOVERY_STATEMENT_TIMEOUT_MS}ms'"))
    session.execute(text(f"SET LOCAL lock_timeout = '{_RECOVERY_LOCK_TIMEOUT_MS}ms'"))


def _recoverable_scopes(
    session: Session,
    kind: RunKind,
    now: datetime,
    *,
    limit: int,
) -> tuple[list[uuid.UUID | None], bool]:
    if not kind.branch_scoped:
        return [None], False

    from backend.models.project_branches import ProjectBranch

    scope = run_column(kind, kind.branch_scope_field)
    latest_dispatch = func.max(run_column(kind, "last_dispatched_at"))
    rows = list(
        session.exec(
            select(scope, latest_dispatch)
            .outerjoin(ProjectBranch, col(ProjectBranch.id) == scope)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.active))
            .where(_actionable_predicate(kind, now))
            .where(
                scope.is_(None) | col(ProjectBranch.status).in_(("active", "merging", "deleting"))
            )
            .group_by(scope)
            .order_by(latest_dispatch.asc().nulls_first(), scope)
            .limit(limit + 1)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    truncated = len(rows) > limit
    rows = rows[:limit]
    return [scope_id for scope_id, _latest_dispatch in rows], truncated


def _progress_reference(kind: RunKind) -> Any:
    return func.coalesce(run_column(kind, "progress_at"), run_column(kind, "first_claimed_at"))


def _actionable_predicate(kind: RunKind, now: datetime) -> Any:
    status = run_column(kind, kind.status_field)
    lease_expires = run_column(kind, "lease_expires_at")
    dispatch_expires = run_column(kind, "dispatch_expires_at")
    deadline = run_column(kind, "deadline_at")
    progress = _progress_reference(kind)
    created = run_column(kind, kind.created_at_field)

    dead_execution = status.in_(kind.statuses.claimed) & (
        lease_expires.is_(None) | (lease_expires < now - kind.reclaim_grace)
    )
    live_silent = (
        status.in_((kind.statuses.running, *kind.statuses.claimed_aliases))
        & (lease_expires >= now)
        & progress.is_not(None)
        & (progress < now - kind.stall_after)
    )
    resumed = (
        (status == kind.statuses.stalled)
        & (lease_expires >= now)
        & progress.is_not(None)
        & (progress >= now - kind.stall_after)
    )
    dispatch_due = (
        status.in_(kind.statuses.queued)
        & (
            (created < now - kind.queued_grace)
            | (run_column(kind, "failure_kind") == FAILURE_INTERRUPTED)
        )
        & (dispatch_expires.is_(None) | (dispatch_expires < now))
        & dispatch.offer_not_deferred(kind, now)
    )
    recoverable = dead_execution | live_silent | resumed | dispatch_due
    if kind.cancel_requested_field is not None:
        recoverable &= run_column(kind, kind.cancel_requested_field).is_(None)
    return deadline.is_(None) | (deadline < now - kind.deadline_grace) | recoverable


def _candidate_rows(
    session: Session, kind: RunKind, now: datetime, *, limit: int
) -> tuple[list[Any], bool]:
    status = run_column(kind, kind.status_field)
    created = run_column(kind, kind.created_at_field)
    rows = list(
        session.exec(
            select(kind.model)
            .where(status.in_(kind.statuses.active), _actionable_predicate(kind, now))
            .order_by(created, run_column(kind, "id"))
            .with_for_update(skip_locked=True, key_share=True)
            .limit(limit + 1)
        ).all()
    )
    return rows[:limit], len(rows) > limit


def _set_status(session: Session, kind: RunKind, run_id: uuid.UUID, status: str) -> None:
    session.execute(
        update(kind.model)
        .where(run_column(kind, "id") == run_id)
        .values(**{kind.status_field: status}),
        execution_options={"synchronize_session": False},
    )


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _failure_values(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """``extra`` plus whatever the kind records on a run the sweep fails."""

    if kind.failure_values is None:
        return extra
    return {**(extra or {}), **kind.failure_values(session, run_id)}


def _recover_row(
    session: Session,
    kind: RunKind,
    run: Any,
    now: datetime,
    outcome: RunRecoveryOutcome,
) -> bool:
    """Recover one locked row; return whether it needs broker dispatch."""

    run_id = cast(uuid.UUID, run.id)
    deadline = run.deadline_at
    if deadline is None:
        deadline = _as_utc(getattr(run, kind.created_at_field)) + kind.max_duration
        session.execute(
            update(kind.model).where(run_column(kind, "id") == run_id).values(deadline_at=deadline),
            execution_options={"synchronize_session": False},
        )

    deadline = _as_utc(deadline)
    if deadline < now - kind.deadline_grace:
        work_units_done = int(run.work_units_done or 0)
        progress = (
            f"{work_units_done} of {run.work_units_total}"
            if run.work_units_total
            else str(work_units_done)
        )
        status, failure_kind = deadline_breach_outcome(kind, run)
        message = (
            f"exceeded its declared {kind.max_duration} budget: {progress} {kind.work_unit}s done"
        )
        extra: dict[str, Any] | None = None
        if (
            status is not None
            and kind.deadline_continues_stage is not None
            and kind.stage_field is not None
        ):
            extra = {kind.stage_field: kind.deadline_continues_stage}
            message += " (budget slice ended; work continues on the next run)"
        if force_fail_run(
            session,
            kind,
            run_id,
            error=message,
            failure_kind=failure_kind,
            status=status,
            values=(
                _failure_values(session, kind, run_id, extra) if failure_kind is not None else extra
            ),
        ):
            if failure_kind is not None:
                outcome.deadline_failures += 1
            else:
                outcome.deadline_continued += 1
        return False

    status = str(getattr(run, kind.status_field))
    raw_attempts = int(run.attempt_count or 0)
    attempts = max(0, raw_attempts)
    if raw_attempts < 0:
        # Repair rows written by the retired unbounded interrupt-handback
        # path before making any retry decision from the counter.
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .values(attempt_count=attempts),
            execution_options={"synchronize_session": False},
        )
    attempt_limit = min(
        int(getattr(run, kind.attempt_limit_field))
        if kind.attempt_limit_field is not None
        else kind.max_attempts,
        kind.max_attempts,
    )
    cancel_field = kind.cancel_requested_field
    if cancel_field is not None and getattr(run, cancel_field) is not None:
        # The subsystem's cancellation finalizer owns this row. Redispatching
        # a dead destructive run would restart work the operator stopped.
        return False
    if status in kind.statuses.claimed and attempts == 0:
        # Old workers deployed alongside the lifecycle columns do not know to
        # increment the new counter. Their live claim is still attempt one.
        attempts = 1
        session.execute(
            update(kind.model).where(run_column(kind, "id") == run_id).values(attempt_count=1),
            execution_options={"synchronize_session": False},
        )

    dead = status in kind.statuses.claimed and (
        run.lease_expires_at is None or _as_utc(run.lease_expires_at) < now - kind.reclaim_grace
    )
    if dead:
        verdict = kind.interrupted_run_verdict(run) if kind.interrupted_run_verdict else None
        if verdict is not None and verdict.error is not None:
            if force_fail_run(
                session,
                kind,
                run_id,
                error=verdict.error,
                failure_kind=FAILURE_INTERRUPTED,
                values=_failure_values(session, kind, run_id),
            ):
                outcome.interrupted_failures += 1
            return False
        interrupted = getattr(run, "failure_kind", None) == FAILURE_INTERRUPTED
        if (interrupted or (verdict is not None and verdict.replay)) and attempts > 0:
            # A worker interrupt (deploy restart, time-limit kill) is not the
            # run's fault: hand the attempt back so a deploy train cannot
            # exhaust the retry budget (same policy the agent-task nodes
            # use). The kind's max_duration deadline remains the
            # hard bound, so a run that only ever gets interrupted still
            # terminates via the deadline arm. failure_kind resets with the
            # handback so one interrupt cannot refund more than one attempt.
            # A replay verdict earns the same refund for a worker that died
            # without recording its interrupt (SIGKILL after the shutdown
            # grace): the kind has shown the attempt changed nothing.
            attempts -= 1
            session.execute(
                update(kind.model)
                .where(run_column(kind, "id") == run_id)
                .values(attempt_count=attempts, failure_kind=None),
                execution_options={"synchronize_session": False},
            )
        if attempts >= attempt_limit:
            if force_fail_run(
                session,
                kind,
                run_id,
                error=f"abandoned after {attempts} of {attempt_limit} attempts",
                failure_kind=FAILURE_ATTEMPT_CAP_EXCEEDED,
                values=_failure_values(session, kind, run_id),
            ):
                outcome.attempt_cap_failures += 1
            return False
        return requeue_and_reserve_dispatch(
            session,
            kind,
            run_id,
            lease_token=run.lease_token,
        )

    progress_at = cast(datetime | None, run.progress_at or run.first_claimed_at)
    lease_live = run.lease_expires_at is not None and _as_utc(run.lease_expires_at) >= now
    progress_at = _as_utc(progress_at) if progress_at is not None else None
    if (
        status in (kind.statuses.running, *kind.statuses.claimed_aliases)
        and lease_live
        and progress_at is not None
        and progress_at < now - kind.stall_after
    ):
        _set_status(session, kind, run_id, kind.statuses.stalled)
        outcome.stalled += 1
        return False
    if (
        status == kind.statuses.stalled
        and lease_live
        and progress_at is not None
        and progress_at >= now - kind.stall_after
    ):
        _set_status(session, kind, run_id, kind.statuses.running)
        outcome.unstalled += 1
        return False

    if status in kind.statuses.queued:
        if kind.queued_dispatch_blocker is not None:
            blocker = kind.queued_dispatch_blocker(session, run)
            if blocker:
                defer_blocked_dispatch(session, kind, run_id, blocker=blocker)
                return False
        return reserve_dispatch(session, kind, run_id)
    return False


def _publish_phase_counts(session: Session, kind: RunKind) -> None:
    status = run_column(kind, kind.status_field)
    rows = session.exec(
        select(status, func.count())
        .where(status.in_(kind.statuses.active))
        .group_by(status)
        .execution_options(include_all_project_branches=True)
    ).all()
    counts = {phase: 0 for phase in ("queued", "running", "stalled")}
    for value, count in rows:
        counts[kind.statuses.phase(value).value] += int(count)
    record_phase_counts(kind.name, counts)


def sweep_run_kind(
    session: Session, kind: RunKind, *, offers: PendingOfferScan | None = None
) -> RunRecoveryOutcome:
    outcome = RunRecoveryOutcome(kind=kind.name)
    remaining = kind.recovery_budget
    dispatches: list[tuple[uuid.UUID, uuid.UUID | None, bool]] = []

    try:
        _apply_recovery_timeouts(session)
        scopes, scope_truncated = _recoverable_scopes(
            session,
            kind,
            utcnow(),
            limit=remaining,
        )
        session.commit()
        outcome.truncated = scope_truncated
    except Exception:
        session.rollback()
        outcome.scope_failures += 1
        logger.exception("run recovery could not discover scopes for %s", kind.name)
        return outcome

    for index, scope in enumerate(scopes):
        if remaining <= 0:
            outcome.truncated = True
            break
        before_scope = replace(outcome)
        scope_dispatches: list[tuple[uuid.UUID, uuid.UUID | None, bool]] = []
        try:
            with selected_branch_scope(scope), settles_branch_runs(session):
                _apply_recovery_timeouts(session)
                scopes_remaining = len(scopes) - index
                scope_budget = max(1, remaining // scopes_remaining)
                rows, truncated = _candidate_rows(
                    session,
                    kind,
                    utcnow(),
                    limit=scope_budget,
                )
                now = utcnow()
                for run in rows:
                    # Read first: reserving the offer clears the reason.
                    waited = run.blocked_reason is not None
                    if _recover_row(session, kind, run, now, outcome):
                        scope_dispatches.append((run.id, scope, waited))
                session.commit()
                dispatches.extend(scope_dispatches)
                remaining -= len(rows)
                outcome.truncated = outcome.truncated or truncated
        except Exception:
            session.rollback()
            outcome = before_scope
            outcome.scope_failures += 1
            logger.exception("run recovery for %s failed in scope %s", kind.name, scope)

    pending = _pending_offers(kind, offers or PendingOfferScan()) if dispatches else None
    for run_id, scope, waited in dispatches:
        if pending is not None and run_id in pending:
            # The reservation was renewed above; the undelivered offer will
            # reach the worker, and a second one would only queue behind it.
            outcome.offers_pending += 1
            continue
        try:
            # Dispatch after the reservation commit, but inside the exact
            # scope used to reserve it. Queue adapters and test doubles may
            # consult ambient scope while serializing branch-owned payloads.
            with selected_branch_scope(scope):
                kind.dispatch(run_id=run_id, project_branch_id=scope)
        except Exception:
            outcome.dispatch_failures += 1
            logger.exception(
                "run %s %s was reserved but could not be dispatched; reservation expiry retries it",
                kind.name,
                run_id,
            )
        else:
            outcome.dispatched += 1
            outcome.turns += waited

    if outcome.truncated:
        record_recovery_truncated(kind.name)
    try:
        _apply_recovery_timeouts(session)
        _publish_phase_counts(session, kind)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("run recovery could not publish phase counts for %s", kind.name)

    record_stalls(kind.name, outcome.stalled)
    record_recovery_dispatches(kind.name, outcome.dispatched - outcome.turns)
    record_recovery_turns(kind.name, outcome.turns)
    record_recovery_offers_pending(kind.name, outcome.offers_pending)
    record_deadline_failures(kind.name, outcome.deadline_failures)
    record_deadline_continued(kind.name, outcome.deadline_continued)
    record_attempt_cap_failures(kind.name, outcome.attempt_cap_failures)
    record_interrupted_failures(kind.name, outcome.interrupted_failures)
    return outcome


def _pending_offers(kind: RunKind, offers: PendingOfferScan) -> set[uuid.UUID] | None:
    if kind.offer_actor is None:
        return None
    try:
        actors = [load() for load in (kind.offer_actor, *kind.other_offer_actors)]
    except Exception:  # noqa: BLE001 - unknown means dispatch as before
        logger.warning(
            "could not load the %s actor; recovery dispatches normally", kind.name, exc_info=True
        )
        return None
    pending: set[uuid.UUID] = set()
    for actor in actors:
        found = offers.run_ids(actor, max_age=kind.max_duration)
        if found is None:
            return None
        pending |= found
    return pending


def sweep_runs(session: Session, *, kinds: tuple[RunKind, ...]) -> list[RunRecoveryOutcome]:
    outcomes: list[RunRecoveryOutcome] = []
    # Kinds sharing a broker queue read one scan of it.
    offers = PendingOfferScan()
    for kind in kinds:
        try:
            outcomes.append(sweep_run_kind(session, kind, offers=offers))
        except Exception:
            session.rollback()
            logger.exception("run recovery for %s failed; other kinds still swept", kind.name)
    return outcomes


__all__ = ["RunRecoveryOutcome", "sweep_run_kind", "sweep_runs"]
