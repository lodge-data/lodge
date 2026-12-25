"""Tell administrators when a tenant nears or reaches an allowance.

Each allowance notifies once per threshold per month: the insert into
``usage_allowance_alerts`` is the deduplication. Recipients are the system
administrators and the tenant's own administrators; the event is owner-only so
project subscriptions never fan it out further.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import ColumnElement, or_
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import UsageAllowanceAlert
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.metering.ai_funding import AI_COST, _included_usage, microusd
from backend.modules.metering.invoices import month_bounds, tenant_policies
from backend.modules.metering.resources import resource_status
from backend.modules.metering.write_gate import cap_microusd, month_to_date

logger = logging.getLogger(__name__)

THRESHOLD_VERB = "tenant.usage.threshold"
#: The spend cap reported as an allowance, in micro-USD of rated usage.
SPEND_CAP_METRIC = "monthly spend cap"
THRESHOLDS = (80, 100)


def _usage_rows(session: Session, tenant: Tenant, month: datetime) -> list[dict]:
    resources, funding, _ = tenant_policies(tenant)
    billed = {a.metric for a in resources.allowances if a.billed} if resources else set()
    rows = [
        {**row, "billed": row["metric"] in billed}
        for row in (resource_status(session, tenant.id) if resources else [])
        if row["limit"] and row["period"] in {"monthly", "total"} and row["used"] is not None
    ]
    cap = spend_cap_row(tenant, month)
    if cap is not None:
        rows.append(cap)
    if funding is not None and funding.included_monthly_usd > 0:
        used, pending = _included_usage(session, tenant.id, month)
        rows.append(
            {
                "metric": AI_COST,
                "limit": microusd(funding.included_monthly_usd),
                "used": used,
                "pending": pending,
                "billed": funding.after_allowance == "bill",
            }
        )
    return rows


def spend_cap_row(tenant: Tenant, month: datetime) -> dict | None:
    """The tenant's spend cap as an allowance row: this month's rated amount against it."""
    limit = cap_microusd(tenant)
    used = month_to_date(tenant, month)
    if limit is None or limit <= 0 or used is None:
        return None
    return {
        "metric": SPEND_CAP_METRIC,
        "limit": limit,
        "used": used,
        "pending": 0,
        "billed": True,
    }


def _recipients(session: Session, tenant_id: uuid.UUID, *, tenant_admins: bool) -> list[uuid.UUID]:
    scope: ColumnElement[bool] = col(User.tenant_id).is_(None)
    if tenant_admins:
        scope = or_(scope, col(User.tenant_id) == tenant_id)
    return list(
        session.exec(
            select(User.id).where(
                col(User.is_active).is_(True), col(User.is_admin).is_(True), scope
            )
        ).all()
    )


def notify_admins(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    verb: str,
    payload: dict,
    tenant_admins: bool = True,
) -> None:
    event = build_domain_event(verb=verb, tenant_id=tenant_id, payload=payload)
    publish_and_persist(session, event)
    for user_id in _recipients(session, tenant_id, tenant_admins=tenant_admins):
        for delivery in ("in_app", "email"):
            session.add(
                Notification(**notification_event_fields(event), user_id=user_id, delivery=delivery)
            )


def send_allowance_alerts(session: Session, *, now: datetime | None = None) -> int:
    """Notify each newly crossed threshold; returns the number of alerts sent."""
    month, _ = month_bounds(now or datetime.now(timezone.utc))
    sent = 0
    for tenant in session.exec(select(Tenant).where(Tenant.status == "active")).all():
        if not any(tenant_policies(tenant)[:2]) and tenant.spend_cap_usd is None:
            continue
        for row in _usage_rows(session, tenant, month):
            percent = (row["used"] + row["pending"]) * 100 // row["limit"]
            for threshold in THRESHOLDS:
                if percent < threshold:
                    continue
                inserted = session.execute(
                    insert(UsageAllowanceAlert)
                    .values(
                        tenant_id=tenant.id,
                        metric=row["metric"],
                        window_start=month,
                        threshold=threshold,
                        sent_at=datetime.now(timezone.utc),
                    )
                    .on_conflict_do_nothing()
                    .returning(col(UsageAllowanceAlert.threshold))
                ).first()
                if inserted is None:
                    continue
                notify_admins(
                    session,
                    tenant_id=tenant.id,
                    verb=THRESHOLD_VERB,
                    payload={
                        "tenant_name": tenant.display_name or tenant.name,
                        "metric": row["metric"],
                        "threshold": threshold,
                        "used": row["used"] + row["pending"],
                        "limit": row["limit"],
                        "billed": row["billed"],
                    },
                )
                sent += 1
    if sent:
        logger.info("Sent %d allowance threshold alerts", sent)
    return sent
