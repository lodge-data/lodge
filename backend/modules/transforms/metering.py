"""Transform metering service.

Append-only per-run cost-attribution events plus aggregation
helpers that read them back. Two distinct write paths:

- :func:`record_usage_event` writes into the caller's session.
  Successful executors use this path so output state and metering
  commit atomically without cross-transaction foreign-key waits.

- :func:`record_usage_event_isolated` opens a **fresh** session
  via a factory registered at app startup, inserts, commits.
  Used by executors so an error-path event can still land
  even when the outer ``with get_session()`` rolls back. Errors
  are logged + swallowed — metering must NEVER break a running
  transform.

Aggregation helpers (:func:`summarize_transform_usage`,
:func:`summarize_project_usage`) read across the whole event
stream within a since-window and return wire-shape dataclasses
ready for the API layer.

Why the split: successful materialization updates the transform row in the
caller's open transaction. A fresh-session usage insert can then wait on its
foreign key until that same caller commits, but the caller cannot commit until
metering returns. Keeping success metering in the caller transaction removes
that cycle. Failed runs still use the fresh-session path because the caller's
transaction will roll back.

Retention is intentionally NOT handled here — the retention
policy sweep operates on generic asset event tables; these rows
will be in scope when that mechanism extends to per-asset-kind
metering.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Iterator, Optional

from sqlalchemy import func, select, text
from sqlmodel import Session

from backend.config import settings
from backend.models.base import utcnow
from backend.models.transforms import Transform
from backend.models.transforms.usage_events import TransformUsageEvent

logger = logging.getLogger(__name__)


def _emit_compute_metering(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    transform_id: uuid.UUID,
    kind: str,
    outcome: str,
    duration_ms: int,
    actor_id: Optional[uuid.UUID] = None,
) -> None:
    """Emit one ``compute_ms`` event into the shared
    ``usage_events`` stream alongside the transform-specific
    ``transform_usage_events`` row that the caller just wrote.

    No-op when ``settings.metering_enabled=false``.

    SAVEPOINT-isolated: an emission failure rolls back ONLY
    this metering write; the primary ``TransformUsageEvent``
    cost-of-record row stays committed via the outer caller's
    transaction. Cost attribution (the existing transforms
    UI + admin page) is critical; the unified metering stream
    can survive a transient outage.

    Negative ``duration_ms`` is refused outright (defensive against
    a clock-skew bug or executor regression) — letting it through
    would silently under-bill compute via ``SUM(quantity)`` going
    negative. Zero is recorded — a sub-millisecond run is still
    a count of one execution and the SUM is unchanged.
    """
    if not settings.metering_enabled:
        return
    if duration_ms < 0:
        logger.error(
            "Refusing to meter negative compute_ms: transform=%s kind=%s outcome=%s duration_ms=%d",
            transform_id,
            kind,
            outcome,
            duration_ms,
        )
        return

    # Lazy import keeps the metering module out of the hot
    # transforms-metering import path when ``metering_enabled=false``.
    from backend.modules.metering import METRIC_COMPUTE_MS
    from backend.modules.metering import record_usage as record_metering

    sp = session.begin_nested()
    try:
        record_metering(
            session,
            tenant_id=tenant_id,
            metric=METRIC_COMPUTE_MS,
            quantity=duration_ms,
            project_id=project_id,
            user_id=actor_id,
            details={
                "transform_id": str(transform_id),
                "kind": kind,
                "outcome": outcome,
            },
        )
        sp.commit()
    except Exception:
        sp.rollback()
        logger.exception(
            "compute_ms metering emission failed transform=%s kind=%s; "
            "primary TransformUsageEvent row still committed",
            transform_id,
            kind,
        )


# Canonical outcome strings. Mirrors the CHECK constraint in
# the migration — kept here as a single source so callers don't
# sprinkle the literal strings across the executors.
OUTCOME_SUCCESS = "success"
OUTCOME_ERROR = "error"


# Module-level factory for fresh sessions. Registered once at
# app startup via :func:`set_session_factory`. Tests inject
# their own factory; production wires the same factory the
# rest of the app uses.
_session_factory: Optional[Callable[[], Session]] = None


def set_session_factory(factory: Optional[Callable[[], Session]]) -> None:
    """Wire the fresh-session factory used by
    :func:`record_usage_event_isolated`. Pass ``None`` to
    disable metering — useful in tests that don't want a
    persisted event side effect.
    """
    global _session_factory
    _session_factory = factory


@dataclass(frozen=True)
class TransformUsageSummary:
    """Aggregate over one transform within a since-window.

    All counts non-negative; ``avg_duration_ms`` rounded to the
    nearest int (duration is recorded as an int so a float here
    would just be misleading precision).
    """

    total_runs: int
    success_runs: int
    error_runs: int
    avg_duration_ms: int
    total_duration_ms: int
    total_output_rows: int
    last_run_at: Optional[datetime]


@dataclass(frozen=True)
class ProjectUsageSummary:
    """Aggregate over a project plus per-transform breakdown.

    The ``per_transform`` map is keyed on transform_id so admin
    UIs can JOIN against the Transform table for display names
    without a second roundtrip.
    """

    total_runs: int
    success_runs: int
    error_runs: int
    total_duration_ms: int
    total_output_rows: int
    per_transform: list[dict[str, Any]]


def record_usage_event(
    session: Session,
    *,
    transform: Transform,
    kind: str,
    outcome: str,
    duration_ms: int,
    output_row_count: Optional[int] = None,
    output_bytes: Optional[int] = None,
    runner_exit_code: Optional[int] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> TransformUsageEvent:
    """Append one event in the caller's session.

    Caller owns the transaction; the helper flushes but does
    NOT commit. The DB CHECK constraints validate ``outcome``,
    ``kind``, and ``duration_ms >= 0`` — we don't re-validate
    here.

    When ``settings.metering_enabled=True``, also
    emits a ``compute_ms`` event into the shared ``usage_events``
    stream so usage dashboards / quotas / billing aggregate
    transform compute alongside other metrics. The metering
    write is SAVEPOINT-isolated — emission failure can't roll
    back the primary ``TransformUsageEvent`` cost record.
    """
    event = TransformUsageEvent(
        transform_id=transform.id,
        project_id=transform.project_id,
        kind=kind,
        outcome=outcome,
        duration_ms=int(duration_ms),
        output_row_count=output_row_count,
        output_bytes=output_bytes,
        runner_exit_code=runner_exit_code,
        emitted_at=utcnow(),
        created_by=actor_id,
        # Inherit tenant_id from the parent Transform so the row is
        # queryable by tenant without a separate backfill once
        # multitenancy is fully enforced.
        tenant_id=transform.tenant_id,
    )
    session.add(event)
    session.flush()
    _emit_compute_metering(
        session,
        tenant_id=transform.tenant_id,
        project_id=transform.project_id,
        transform_id=transform.id,
        kind=kind,
        outcome=outcome,
        duration_ms=int(duration_ms),
        actor_id=actor_id,
    )
    return event


@contextmanager
def _open_fresh_session() -> Iterator[Optional[Session]]:
    """Context manager: yields a fresh Session if a factory is
    registered, else ``None`` (the caller short-circuits).

    The factory's return value is itself a context manager —
    production wraps a real ``Session`` (which implements
    ``__enter__/__exit__`` natively), tests wrap a fixture-
    bound session in a class that no-ops on close. Either way
    we delegate lifecycle to the factory's own context manager
    so we never directly call ``close`` on something we don't
    own.
    """
    if _session_factory is None:
        yield None
        return
    with _session_factory() as session:
        yield session


def record_usage_event_isolated(
    *,
    transform_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    kind: str,
    outcome: str,
    duration_ms: int,
    output_row_count: Optional[int] = None,
    output_bytes: Optional[int] = None,
    runner_exit_code: Optional[int] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> None:
    """Open a fresh session, append one event, commit. Errors
    are logged + swallowed — metering must NEVER propagate a
    failure that breaks a running transform.

    Used by the executors' ``finally`` blocks so the event
    lands even when the surrounding ``with get_session()`` is
    about to roll back on an error.

    No-op if the session factory hasn't been registered (e.g.
    standalone scripts that don't need metering, or tests that
    explicitly disable it).
    """
    try:
        with _open_fresh_session() as session:
            if session is None:
                # Production paths register the factory at app
                # startup (see main.py lifespan). A missing
                # factory in production means a worker imported
                # an executor before the lifespan ran — a
                # misconfiguration that would otherwise drop
                # cost data silently. Log loud so the metric-
                # absence is visible in ops logs even if the
                # transform itself succeeds.
                logger.warning(
                    "transform metering factory not registered; "
                    "event dropped (transform=%s outcome=%s "
                    "duration_ms=%d)",
                    transform_id,
                    outcome,
                    duration_ms,
                )
                return
            bind = session.get_bind()
            if bind.dialect.name == "postgresql":
                # Isolated error metering must never wait indefinitely on locks
                # retained by the failed caller transaction. The event is
                # best-effort; primary transform completion is authoritative.
                session.execute(text("SET LOCAL lock_timeout = '1000ms'"))
            event = TransformUsageEvent(
                transform_id=transform_id,
                project_id=project_id,
                tenant_id=tenant_id,
                kind=kind,
                outcome=outcome,
                duration_ms=int(duration_ms),
                output_row_count=output_row_count,
                output_bytes=output_bytes,
                runner_exit_code=runner_exit_code,
                emitted_at=utcnow(),
                created_by=actor_id,
            )
            session.add(event)
            session.flush()
            _emit_compute_metering(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                transform_id=transform_id,
                kind=kind,
                outcome=outcome,
                duration_ms=int(duration_ms),
                actor_id=actor_id,
            )
            session.commit()
    except Exception:
        logger.exception(
            "Failed to record transform usage event: transform=%s outcome=%s",
            transform_id,
            outcome,
        )


def summarize_transform_usage(
    session: Session,
    transform_id: uuid.UUID,
    since: datetime,
) -> TransformUsageSummary:
    """Aggregate one transform over a since-window.

    Empty period (no rows) returns zero counts + ``None`` for
    ``last_run_at``. Never raises on a transform with no
    history — UI tiles depend on this wire-shape.
    """
    rollup_stmt = (
        select(
            func.count(TransformUsageEvent.id).label("total"),
            func.coalesce(func.sum(TransformUsageEvent.duration_ms), 0).label("total_duration"),
            func.coalesce(func.sum(TransformUsageEvent.output_row_count), 0).label(
                "total_output_rows"
            ),
            func.max(TransformUsageEvent.emitted_at).label("last_run_at"),
        )
        .where(TransformUsageEvent.transform_id == transform_id)
        .where(TransformUsageEvent.emitted_at >= since)
    )
    total, total_duration, total_output_rows, last_run_at = session.execute(rollup_stmt).one()

    # Per-outcome counts in a separate query so the SQL stays
    # readable. Both indexes cover (transform_id, emitted_at)
    # so the second query hits the same index page — no
    # measurable extra cost on the read path.
    outcome_stmt = (
        select(TransformUsageEvent.outcome, func.count(TransformUsageEvent.id))
        .where(TransformUsageEvent.transform_id == transform_id)
        .where(TransformUsageEvent.emitted_at >= since)
        .group_by(TransformUsageEvent.outcome)
    )
    by_outcome = dict(session.execute(outcome_stmt).all())

    total_int = int(total)
    total_duration_int = int(total_duration)
    avg_duration_ms = round(total_duration_int / total_int) if total_int > 0 else 0

    return TransformUsageSummary(
        total_runs=total_int,
        success_runs=int(by_outcome.get(OUTCOME_SUCCESS, 0)),
        error_runs=int(by_outcome.get(OUTCOME_ERROR, 0)),
        avg_duration_ms=avg_duration_ms,
        total_duration_ms=total_duration_int,
        total_output_rows=int(total_output_rows),
        last_run_at=last_run_at,
    )


def summarize_project_usage(
    session: Session,
    project_id: uuid.UUID,
    since: datetime,
) -> ProjectUsageSummary:
    """Aggregate one project over a since-window plus per-
    transform breakdown sorted by total_duration_ms descending."""
    rollup_stmt = (
        select(
            func.count(TransformUsageEvent.id),
            func.coalesce(func.sum(TransformUsageEvent.duration_ms), 0),
            func.coalesce(func.sum(TransformUsageEvent.output_row_count), 0),
        )
        .where(TransformUsageEvent.project_id == project_id)
        .where(TransformUsageEvent.emitted_at >= since)
    )
    total_runs, total_duration_ms, total_output_rows = session.execute(rollup_stmt).one()

    outcome_stmt = (
        select(TransformUsageEvent.outcome, func.count(TransformUsageEvent.id))
        .where(TransformUsageEvent.project_id == project_id)
        .where(TransformUsageEvent.emitted_at >= since)
        .group_by(TransformUsageEvent.outcome)
    )
    by_outcome = dict(session.execute(outcome_stmt).all())

    breakdown_stmt = (
        select(
            TransformUsageEvent.transform_id,
            func.count(TransformUsageEvent.id).label("runs"),
            func.coalesce(func.sum(TransformUsageEvent.duration_ms), 0).label("total_duration_ms"),
            func.coalesce(func.sum(TransformUsageEvent.output_row_count), 0).label(
                "total_output_rows"
            ),
            func.max(TransformUsageEvent.emitted_at).label("last_run_at"),
        )
        .where(TransformUsageEvent.project_id == project_id)
        .where(TransformUsageEvent.emitted_at >= since)
        .group_by(TransformUsageEvent.transform_id)
        # Wrap the ORDER BY aggregate in coalesce for parity
        # with every other sum() in this query — keeps the
        # ordering well-defined if a future migration relaxes
        # ``duration_ms`` to NULLABLE (the SELECT-list
        # ``total_duration_ms`` already coalesces to 0; without
        # the same here, a NULL-summing group would sort to a
        # different position than what it reports).
        .order_by(func.coalesce(func.sum(TransformUsageEvent.duration_ms), 0).desc())
    )
    per_transform = [
        {
            "transform_id": row[0],
            "runs": int(row[1]),
            "total_duration_ms": int(row[2]),
            "total_output_rows": int(row[3]),
            "last_run_at": row[4],
        }
        for row in session.execute(breakdown_stmt).all()
    ]

    return ProjectUsageSummary(
        total_runs=int(total_runs),
        success_runs=int(by_outcome.get(OUTCOME_SUCCESS, 0)),
        error_runs=int(by_outcome.get(OUTCOME_ERROR, 0)),
        total_duration_ms=int(total_duration_ms),
        total_output_rows=int(total_output_rows),
        per_transform=per_transform,
    )


__all__ = [
    "OUTCOME_ERROR",
    "OUTCOME_SUCCESS",
    "ProjectUsageSummary",
    "TransformUsageSummary",
    "record_usage_event",
    "record_usage_event_isolated",
    "set_session_factory",
    "summarize_project_usage",
    "summarize_transform_usage",
]
