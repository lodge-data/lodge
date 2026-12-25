"""Current-window usage per scope, read exactly without a per-operation counter.

``usage_admissions`` is the ledger: one row per admitted operation, settled
once with its actual usage. ``usage_balances`` keeps each scope's current-window
totals so an allowance check does not sum a month of ledger rows. No admission
or settlement writes a balance row:

* outstanding reservations (``pending``) and in-flight operations (``active``)
  are counted from the unsettled ledger rows themselves;
* settled usage reaches ``usage_balances.windows`` through ``fold_settled_usage``,
  which marks a batch of settled rows ``in_balance`` and adds their usage to the
  windows in the same transaction, so a row is counted there exactly once;
* ``balance_state`` reads the windows, the unsettled rows and the settled rows
  not yet folded in ONE statement, so it sees one snapshot: a row is either in
  the windows or in the tail, never both and never neither.

The partial index ``ix_usage_admission_open`` covers exactly the rows a read
adds on top of the windows (unsettled, or settled and not yet folded), so a
read costs the in-flight operations plus at most one fold interval of
settlements, however busy the scope.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple

from sqlalchemy import BigInteger, and_, case, cast, false, func, literal, not_, or_, text
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlmodel import Session, col, select

from backend.models.usage.admissions import UsageAdmission, UsageBalance

_KEY = [col(UsageBalance.scope), col(UsageBalance.metric), col(UsageBalance.payer)]

#: Settled rows folded into the windows per statement.
FOLD_BATCH = 5000

# Takes settled rows that are not yet in the windows and marks them folded.
# SKIP LOCKED lets two folders run at once without waiting on each other; the
# predicate restates the partial index's so the scan stays on that index. A row
# started in an hour this host's clock has not reached yet (clock skew between
# the admitting host and the folder) is left for a later fold: folding it now
# would add it to no current window and drop it from the windows for good.
_TAKE_SETTLED = text(
    """
    UPDATE usage_admissions SET in_balance = true
    WHERE id IN (
        SELECT id FROM usage_admissions
        WHERE (actual IS NULL OR NOT in_balance) AND actual IS NOT NULL
          AND started_at < :hour_end
        LIMIT :batch
        FOR UPDATE SKIP LOCKED
    )
    RETURNING tenant_id, metric, payer, started_at, actual
    """
)


class BalanceState(NamedTuple):
    """One scope's committed usage, as of a single snapshot."""

    windows: dict[str, Any]
    #: Reserved quantity of every unsettled admission.
    pending: int
    #: Number of unsettled admissions (in-flight operations).
    active: int
    #: Settled usage started at or after ``since`` and not yet in ``windows``.
    unfolded: int


def windows(now: datetime) -> dict[str, str]:
    now = now.astimezone(timezone.utc)
    return {
        "total": "1970-01-01T00:00:00+00:00",
        "monthly": now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat(),
        "daily": now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
        "hourly": now.replace(minute=0, second=0, microsecond=0).isoformat(),
    }


def _scope(tenant_id: uuid.UUID | None) -> str:
    return str(tenant_id) if tenant_id is not None else "deployment"


def balance_state(
    session: Session,
    tenant_id: uuid.UUID | None,
    metric: str,
    payer: str,
    *,
    since: datetime | None = None,
) -> BalanceState:
    """The scope's windows, open admissions and unfolded usage in one statement."""
    stored = (
        select(UsageBalance.windows)
        .where(
            UsageBalance.scope == _scope(tenant_id),
            UsageBalance.metric == metric,
            UsageBalance.payer == payer,
        )
        .scalar_subquery()
    )
    unsettled = col(UsageAdmission.actual).is_(None)
    unfolded = (
        and_(col(UsageAdmission.actual).is_not(None), col(UsageAdmission.started_at) >= since)
        if since is not None
        else false()
    )
    row = session.exec(
        select(
            stored,
            func.coalesce(func.sum(UsageAdmission.reserved).filter(unsettled), 0),
            func.count().filter(unsettled),
            func.coalesce(func.sum(UsageAdmission.actual).filter(unfolded), 0),
        ).where(
            col(UsageAdmission.tenant_id).is_(None)
            if tenant_id is None
            else col(UsageAdmission.tenant_id) == tenant_id,
            UsageAdmission.metric == metric,
            UsageAdmission.payer == payer,
            or_(unsettled, not_(col(UsageAdmission.in_balance))),
        )
    ).one()
    return BalanceState(row[0] or {}, int(row[1] or 0), int(row[2] or 0), int(row[3] or 0))


def _additions(quantity: int, started_at: datetime, current: dict[str, str]) -> dict[str, int]:
    """What ``quantity`` adds to each current window: only those it was admitted in."""
    admitted = windows(started_at)
    return {
        period: quantity if admitted[period] == start else 0 for period, start in current.items()
    }


def _window_update(additions: dict[str, int], current: dict[str, str]):
    """The ``windows`` expression that adds ``additions`` to every window still current."""
    stored = col(UsageBalance.windows)
    periods = []
    for period, start in current.items():
        # Usage stays in a window only while that window is still current.
        kept = case(
            (
                stored[period]["start"].astext == start,
                func.coalesce(cast(stored[period]["used"].astext, BigInteger), 0),
            ),
            else_=literal(0, BigInteger),
        )
        periods += [
            literal(period),
            func.jsonb_build_object(
                literal("start"),
                literal(start),
                literal("used"),
                kept + literal(additions.get(period, 0), BigInteger),
            ),
        ]
    return stored.op("||")(cast(func.jsonb_build_object(*periods), JSONB))


def _add_to_windows(
    session: Session,
    tenant_id: uuid.UUID | None,
    metric: str,
    payer: str,
    additions: dict[str, int],
    current: dict[str, str],
) -> None:
    fresh = {
        period: {"start": start, "used": additions.get(period, 0)}
        for period, start in current.items()
    }
    stmt = insert(UsageBalance).values(
        scope=_scope(tenant_id), metric=metric, payer=payer, windows=fresh
    )
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=_KEY, set_={"windows": _window_update(additions, current)}
        )
    )


def record_usage(
    session: Session,
    tenant_id: uuid.UUID | None,
    metric: str,
    payer: str,
    quantity: int,
    started_at: datetime,
) -> None:
    """Add usage recorded without an open admission (already ``in_balance``)."""
    current = windows(datetime.now(timezone.utc))
    _add_to_windows(
        session, tenant_id, metric, payer, _additions(quantity, started_at, current), current
    )


def fold_settled_usage(session: Session, *, batch: int = FOLD_BATCH) -> int:
    """Fold up to ``batch`` settled admissions into the windows; returns how many.

    The rows are marked and the windows updated in the caller's transaction, so
    a rollback leaves both untouched and the rows are folded by a later call.
    """
    current = windows(datetime.now(timezone.utc))
    hour_end = datetime.fromisoformat(current["hourly"]) + timedelta(hours=1)
    rows = session.execute(_TAKE_SETTLED, {"batch": batch, "hour_end": hour_end}).all()
    totals: dict[tuple[uuid.UUID | None, str, str], dict[str, int]] = defaultdict(
        lambda: dict.fromkeys(current, 0)
    )
    for tenant_id, metric, payer, started_at, actual in rows:
        added = totals[(tenant_id, metric, payer)]
        for period, amount in _additions(int(actual), started_at, current).items():
            added[period] += amount
    # A stable order keeps two folders (and the request-usage flush, which uses
    # the same order) from deadlocking on the balance rows they share.
    for (tenant_id, metric, payer), added in sorted(
        totals.items(), key=lambda item: (str(item[0][0] or ""), item[0][1], item[0][2])
    ):
        if any(added.values()):
            _add_to_windows(session, tenant_id, metric, payer, added, current)
    return len(rows)
