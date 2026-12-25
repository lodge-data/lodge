"""Active-users gauge sampler.

Periodic sampler that counts distinct ``actor_id`` values on
``domain_events`` within a trailing window, grouped by tenant,
and writes one ``active_users`` gauge event per tenant.

The metric is daily-active-users (DAU) at the default 24-hour
window. Operators who want WAU/MAU can tune
``active_users_window_hours`` — the window is recorded in the
event's ``details`` so dashboards can label the gauge correctly
when the window is non-default.

Why per-tenant emerges naturally here (vs the instance-only
storage_bytes deferral): ``domain_events`` already carries
``tenant_id`` (TenantMixin) and ``actor_id`` (FK to
users, populated by every emission site that runs in a request
context). A single GROUP BY query gives per-tenant counts at no
extra walk cost, so there's no reason to ship instance-only first.

NULL ``actor_id`` rows are excluded from the count: system-generated
events (scheduled-task DomainEvents, notification dispatcher events)
have no acting user and shouldn't inflate DAU. NULL ``tenant_id``
rows ARE counted under the instance-default bucket (matching
the metering "NULL tenant = instance default" convention).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlmodel import Session, col

from backend.config import settings
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.modules.metering import METRIC_ACTIVE_USERS, record_usage

logger = logging.getLogger(__name__)


def sample_active_users(
    session: Session,
    *,
    window_hours: Optional[int] = None,
    now: Optional[datetime] = None,
) -> dict[Optional[uuid.UUID], int]:
    """Count distinct active users per tenant in the trailing
    ``window_hours`` window and write one ``active_users`` event
    per tenant that has any active users.

    Returns a mapping of ``tenant_id`` (or ``None`` for the
    instance-default bucket) to the count, primarily for
    observability + tests.

    No-op when ``settings.metering_enabled=false``.

    Tenants with zero active users in the window do not emit a
    row — distinguishing "zero active" from "no signal" requires
    enumerating the tenant table, which is deliberately out of
    scope for this sampler. Dashboards reading the stream should
    treat absence as zero.
    """
    if not settings.metering_enabled:
        return {}

    hours = window_hours if window_hours is not None else settings.active_users_window_hours
    if hours <= 0:
        logger.error(
            "active_users sample: window_hours=%d is not positive; refusing",
            hours,
        )
        return {}

    current = now or utcnow()
    # Coerce to aware-UTC if a naive value sneaks in via test wiring.
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    cutoff = current - timedelta(hours=hours)

    stmt = (
        select(
            col(DomainEvent.tenant_id),
            func.count(func.distinct(col(DomainEvent.actor_id))).label("count"),
        )
        .where(col(DomainEvent.emitted_at) >= cutoff)
        .where(col(DomainEvent.actor_id).is_not(None))
        .group_by(col(DomainEvent.tenant_id))
    )
    rows = session.execute(stmt).all()

    counts: dict[Optional[uuid.UUID], int] = {}
    details_template = {
        "window_hours": hours,
        "cutoff": cutoff.isoformat(),
    }
    for tenant_id, count in rows:
        quantity = int(count)
        # Fresh dict per row: ``record_usage`` stores the
        # reference, not a copy, so a single shared dict would
        # let any downstream mutation propagate to every already-
        # inserted row's JSONB. Cheap shallow copy keeps each
        # row independent.
        record_usage(
            session,
            tenant_id=tenant_id,
            metric=METRIC_ACTIVE_USERS,
            quantity=quantity,
            details=dict(details_template),
        )
        counts[tenant_id] = quantity

    if counts:
        session.commit()

    return counts


__all__ = ["sample_active_users"]
