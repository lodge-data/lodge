"""Progress reporting, which is the only thing allowed to move the progress clock.

The rule that makes a stall detectable: ``progress_at`` advances only when a
counter actually increased. Republishing the same ``completed``/``total`` on
every loop iteration is not progress, and treating it as progress is what let
a stuck branch purge sit at the same count looking healthy.

Written from a short side transaction, on a dedicated progress pool, so
a run's own long transaction does not have to commit before an operator can
see where it got to, and so a progress write cannot queue behind the work it
is reporting on.
"""

from __future__ import annotations

import uuid
from typing import Any, cast

from sqlalchemy import case, func, select, update
from sqlalchemy.engine import CursorResult

from backend.core.runtime.contract import RunKind, run_column
from backend.core.runtime.lease import RunLeaseLost
from backend.core.runtime.sessions import SessionFactory
from backend.models.base import utcnow


class RunCancellationRequested(RuntimeError):
    """The run still owns its lease, but an operator requested cancellation."""


def report_progress(
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
    done: int | None = None,
    total: int | None = None,
    stage: str | None = None,
    values: dict[str, Any] | None = None,
    session_factory: SessionFactory,
    cancel_requested_field: str | None = None,
) -> bool:
    """Publish run-level progress. Returns True when the progress clock moved.

    ``done`` is run-level and monotonic: it counts the same unit from the
    first stage to the last, so a progress bar does not jump back to zero at
    every stage boundary and an operator can tell a stage transition from a
    restart. Stage-local counters stay in the subsystem's own columns and can
    be passed through ``values``.

    Fenced (F1): a worker that has lost its lease learns it here, at the next
    checkpoint it reaches, instead of writing over somebody else's run.
    """

    # The caller supplies the pool, and it must not be the heartbeat one.
    # Progress writes at work frequency (per batch, per few thousand rows);
    # the heartbeat engine has its own small configured pool precisely so liveness
    # never queues behind work. Defaulting progress onto it meant a handful of
    # concurrent runs could exhaust those connections and time a beat out --
    # which expires a lease, which reclaims a live run, which is the
    # double-dispatch this module exists to prevent. Required rather than
    # defaulted so the choice is made at every call site.
    factory = session_factory
    now = utcnow()
    done_column = run_column(kind, "work_units_done")
    progress_column = run_column(kind, "progress_at")
    status_column = run_column(kind, kind.status_field)

    payload: dict[str, Any] = dict(values or {})
    if total is not None:
        payload["work_units_total"] = total
    if stage is not None and kind.stage_field is not None:
        payload[kind.stage_field] = stage
    if done is not None:
        advanced = done > done_column
        payload["work_units_done"] = func.greatest(done_column, done)
        payload["progress_at"] = case((advanced, now), else_=progress_column)
        # Self-healing: a run that starts moving again stops being flagged,
        # without waiting for the sweep's next tick.
        payload[kind.status_field] = case(
            ((advanced & (status_column == kind.statuses.stalled)), kind.statuses.running),
            else_=status_column,
        )
    if not payload:
        return False

    cancel_column = (
        run_column(kind, cancel_requested_field) if cancel_requested_field is not None else None
    )
    statement = (
        update(kind.model)
        .where(run_column(kind, "id") == run_id)
        .where(run_column(kind, "lease_token") == lease_token)
        .where(status_column.in_(kind.statuses.claimed))
        # DuckDB can invoke a progress callback on a native thread. ContextVar
        # branch state does not cross that boundary, so the branch DML guard
        # would otherwise append its Main-only predicate and turn a
        # valid fenced update into a false lease loss. The exact run id and
        # fencing token remain the authorization boundary for this update.
        .execution_options(
            include_all_project_branches=True,
            _allow_cross_branch_fenced_update=True,
        )
    )
    if cancel_column is not None:
        statement = statement.where(cancel_column.is_(None))

    with factory() as session:
        result = cast(
            "CursorResult[Any]",
            session.execute(
                statement.values(**payload).returning(progress_column),
                execution_options={"synchronize_session": False},
            ),
        )
        row = result.first()
        if row is None:
            if cancel_column is not None:
                cancellation = session.execute(
                    select(cancel_column)
                    .where(run_column(kind, "id") == run_id)
                    .where(run_column(kind, "lease_token") == lease_token)
                    .where(status_column.in_(kind.statuses.claimed))
                    .execution_options(include_all_project_branches=True)
                ).scalar_one_or_none()
                if cancellation is not None:
                    session.rollback()
                    raise RunCancellationRequested(f"{kind.name} run {run_id} was cancelled")
            session.rollback()
            raise RunLeaseLost(f"{kind.name} run {run_id} lease was superseded")
        session.commit()
    return bool(done is not None and row[0] == now)


__all__ = ["RunCancellationRequested", "report_progress"]
