"""Serialize admission and settlement before resource-consuming operations.

Reservations do not expire automatically: a lost worker may still be spending.
An uncertain operation keeps its reservation until reconciled. Settlement never
interrupts an accepted operation, even when its actual cost exceeds the estimate.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.balances import balance_state, windows
from backend.modules.metering.pipeline_run_attribution import attribution_details


class AdmissionRefused(Exception):
    """An allowance could not admit another operation."""

    def __init__(self, metric: str, reason: str = "allowance_exhausted") -> None:
        self.metric = metric
        self.reason = reason
        super().__init__(f"{metric}: {reason}")


def lock_scope(session: Session, tenant_id: uuid.UUID | None, metric: str) -> None:
    """Transaction-scoped lock shared by admission and settlement across workers."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
        {"scope": f"usage:{tenant_id or 'deployment'}:{metric}"},
    )


def committed_usage(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    metric: str,
    since: datetime,
    payer: str = "lodge",
) -> tuple[int, int]:
    """Return settled usage and all outstanding commitments, including older jobs."""
    current_windows = windows(datetime.now().astimezone())
    window = next(
        (period for period, start in current_windows.items() if start == since.isoformat()), None
    )
    if window is not None:
        state = balance_state(session, tenant_id, metric, payer, since=since)
        value = state.windows.get(window, {})
        used = value.get("used", 0) if value.get("start") == since.isoformat() else 0
        return int(used) + state.unfolded, state.pending
    scope = (
        UsageAdmission.tenant_id == tenant_id,
        UsageAdmission.metric == metric,
        UsageAdmission.payer == payer,
    )
    actual = session.exec(
        select(func.coalesce(func.sum(UsageAdmission.actual), 0)).where(
            *scope,
            UsageAdmission.started_at >= since,
            col(UsageAdmission.actual).is_not(None),
        )
    ).one()
    pending = session.exec(
        select(func.coalesce(func.sum(UsageAdmission.reserved), 0)).where(
            *scope,
            col(UsageAdmission.actual).is_(None),
        )
    ).one()
    return int(actual or 0), int(pending or 0)


def reserve(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    metric: str,
    quantity: int,
    limit: int | None,
    since: datetime,
    operation_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    payer: str = "lodge",
    details: dict[str, Any] | None = None,
) -> UsageAdmission:
    """Reserve atomically; the caller commits before starting external work.

    Each attempt has its own operation id. Reusing an id refuses execution rather
    than returning an existing reservation and accidentally running paid work twice.
    The admission row is the whole reservation: ``pending`` and ``active`` are
    counted from unsettled rows, so no shared counter row is written here.
    """
    if quantity < 0 or (limit is not None and limit < 0):
        raise ValueError("Resource quantities and limits must be nonnegative")
    # The deployment-wide lock serialises a DECISION: read what is committed,
    # compare with the limit, then commit more. With no limit there is no
    # decision, only a ledger row. Taking the wide lock anyway made every
    # metered operation in the deployment queue behind every other (35,000 s
    # of waiting in 30 hours).
    if limit is not None:
        lock_scope(session, tenant_id, metric)
    existing = session.exec(
        select(UsageAdmission.id).where(
            UsageAdmission.tenant_id == tenant_id,
            UsageAdmission.metric == metric,
            UsageAdmission.operation_id == operation_id,
        )
    ).first()
    if existing is not None:
        raise AdmissionRefused(metric, "duplicate_attempt")
    if limit is not None:
        used, pending = committed_usage(
            session,
            tenant_id=tenant_id,
            metric=metric,
            since=since,
            payer=payer,
        )
        if used + pending >= limit or used + pending + quantity > limit:
            raise AdmissionRefused(metric)
    row = UsageAdmission(
        tenant_id=tenant_id,
        operation_id=operation_id,
        metric=metric,
        reserved=quantity,
        payer=payer,
        # Financial admissions belong to the tenant, across every project branch.
        # Project identity is audit attribution, never branch-owned mutable state.
        details={
            **(details or {}),
            **attribution_details(),
            "project_id": str(project_id) if project_id else None,
        },
    )
    session.add(row)
    session.flush()
    return row


def settle(
    session: Session,
    *,
    admission_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actual: int | None,
    failed: bool = False,
) -> None:
    """Idempotently settle known usage or retain an uncertain request's commitment."""
    settle_many(session, [(admission_id, tenant_id, actual)], failed=failed)


def settle_many(
    session: Session,
    items: list[tuple[uuid.UUID, uuid.UUID | None, int | None]],
    *,
    failed: bool = False,
) -> None:
    """Settle several admissions of one operation in the caller's transaction."""
    for admission_id, tenant_id, actual in items:
        _settle_admission(
            session, admission_id=admission_id, tenant_id=tenant_id, actual=actual, failed=failed
        )
    session.flush()


def _settle_admission(
    session: Session,
    *,
    admission_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actual: int | None,
    failed: bool,
) -> None:
    """Mark one admission settled; its usage moves from pending to the unfolded tail."""
    if actual is not None and actual < 0:
        raise ValueError("Actual usage must be nonnegative")
    # No deployment-wide lock: the admission row is taken FOR UPDATE below, and
    # one UPDATE of it moves the usage from ``pending`` (unsettled) to the
    # unfolded tail (settled, not ``in_balance``), which a balance read sees
    # atomically. A reservation deciding at the same moment may see the
    # pending amount before this settlement commits, which only ever refuses
    # early, never admits over the limit.
    row = session.exec(
        select(UsageAdmission)
        .where(
            UsageAdmission.id == admission_id,
            UsageAdmission.tenant_id == tenant_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    if row.actual is not None:
        if row.actual != actual:
            raise ValueError("Settlement disagrees with the recorded usage")
        return
    row.actual = actual
    row.status = "uncertain" if actual is None else "failed" if failed else "completed"
    row.settled_at = utcnow() if actual is not None else None
    # ``fold_settled_usage`` adds the usage to the balance windows and sets it back.
    row.in_balance = actual is None
    session.add(row)
