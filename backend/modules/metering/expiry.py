"""Settle reservations whose operation cannot still be running.

A crashed request, worker, or realtime service never settles its admission, so
the reservation stays pending forever: it holds a concurrency slot, inflates
``pending`` in every later admission decision, and blocks invoice finalization.

Request, operation, and connection reservations follow their configured hard
ceilings. Worker reservations need independent evidence: not every worker runs
in an Azure Job, and a timeout does not establish its actual usage. AI and
worker reservations stay open until their actual usage is reconciled.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import settle

logger = logging.getLogger(__name__)

EXPIRY: dict[str, timedelta] = {
    "request": timedelta(hours=1),
    "operation": timedelta(hours=6),
    "connection": timedelta(days=7),
}
_BATCH = 500


def settle_expired_reservations(session: Session, *, now: datetime | None = None) -> int:
    """Settle one batch of expired reservations; returns how many were settled."""
    now = now or datetime.now(timezone.utc)
    kind = UsageAdmission.details["kind"].astext
    expired = or_(
        *(
            and_(kind == name, col(UsageAdmission.started_at) < now - ceiling)
            for name, ceiling in EXPIRY.items()
        ),
    )
    rows = session.exec(
        select(UsageAdmission)
        .where(col(UsageAdmission.actual).is_(None), expired)
        .order_by(col(UsageAdmission.started_at))
        .limit(_BATCH)
    ).all()
    settled = 0
    for row in rows:
        row_kind = row.details["kind"]
        ceiling = EXPIRY[row_kind]
        try:
            with session.begin_nested():
                settle(
                    session,
                    admission_id=row.id,
                    tenant_id=row.tenant_id,
                    actual=row.reserved,
                    failed=True,
                )
                row.details = {
                    **row.details,
                    "settled_by": "expiry",
                    "expired_after_s": int(ceiling.total_seconds()),
                }
                session.add(row)
        except ValueError:
            # Settled concurrently with a different quantity; that one stands.
            logger.warning("Expired reservation %s was settled elsewhere", row.id)
            continue
        settled += 1
    if settled:
        logger.warning("Settled %d expired usage reservations", settled)
    return settled
