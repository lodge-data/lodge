"""Admission and settlement for SMS Lodge pays for on its own Twilio account.

A tenant's Lodge-funded messages are reserved before Twilio is called and
settled to the price Twilio reports. Tenants without an ``sms_funding`` policy
cannot send on Lodge's account at all; they connect their own Twilio account.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlmodel import Session, col, select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import (
    AdmissionRefused,
    committed_usage,
    reserve,
    settle,
)
from backend.modules.metering.ai_funding import microusd, month_start
from backend.modules.metering.policy import SMSFundingPolicy

SMS_COST = "sms_cost_microusd"

#: Twilio usually prices a message within minutes; past this we settle at the
#: reservation and record that the price was never reported.
PRICE_WAIT = timedelta(hours=24)


def sms_funding_policy(
    session: Session, tenant_id: uuid.UUID | None, *, allow_inactive: bool = False
) -> SMSFundingPolicy | None:
    if tenant_id is None:
        return None
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or (tenant.status != "active" and not allow_inactive):
        raise AdmissionRefused(SMS_COST, "tenant_unavailable")
    raw = (tenant.settings_json or {}).get("sms_funding")
    return SMSFundingPolicy.model_validate(raw) if raw is not None else None


def admit_lodge_sms(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID | None,
    segments: int,
    details: dict[str, Any],
) -> UsageAdmission:
    """Reserve one Lodge-funded message; the caller commits before sending."""
    if segments < 1:
        raise ValueError("A message has at least one segment")
    policy = sms_funding_policy(session, tenant_id)
    if policy is None:
        raise AdmissionRefused(SMS_COST, "lodge_sms_not_enabled")
    billed = policy.after_allowance == "bill"
    since = month_start()
    limit = microusd(policy.included_monthly_usd)
    return reserve(
        session,
        tenant_id=tenant_id,
        metric=SMS_COST,
        quantity=microusd(policy.reservation_usd_per_segment) * segments,
        limit=None if billed else limit,
        since=since,
        operation_id=uuid.uuid4(),
        project_id=project_id,
        payer="lodge",
        details={**details, "segments": segments},
    )


def attach_message(session: Session, admission_id: uuid.UUID, tenant_id: uuid.UUID, sid: str):
    """Record which Twilio message an admission paid for, so its price can settle."""
    row = session.exec(
        select(UsageAdmission).where(
            UsageAdmission.id == admission_id, UsageAdmission.tenant_id == tenant_id
        )
    ).one()
    row.details = {**row.details, "message_sid": sid}
    session.add(row)


def settle_lodge_sms(
    session: Session,
    *,
    admission_id: uuid.UUID,
    tenant_id: uuid.UUID,
    price_usd: str | float | None,
    sent: bool,
) -> None:
    """Settle to Twilio's price; a message Twilio never accepted costs nothing."""
    row = session.exec(
        select(UsageAdmission).where(
            UsageAdmission.id == admission_id, UsageAdmission.tenant_id == tenant_id
        )
    ).one()
    if not sent:
        actual, known = 0, True
    elif price_usd is None:
        actual, known = row.reserved, False
    else:
        # Twilio reports charges as negative decimal strings, e.g. "-0.00790".
        actual, known = microusd(abs(Decimal(str(price_usd)))), True
    settle(session, admission_id=row.id, tenant_id=tenant_id, actual=actual, failed=not sent)
    row.details = {**row.details, "pricing_known": known, "price_usd": price_usd}
    session.add(row)


def unsettled_lodge_sms(session: Session, *, older_than: timedelta, limit: int = 200):
    cutoff = datetime.now(timezone.utc) - older_than
    return session.exec(
        select(UsageAdmission)
        .where(
            UsageAdmission.metric == SMS_COST,
            UsageAdmission.payer == "lodge",
            col(UsageAdmission.actual).is_(None),
            UsageAdmission.started_at <= cutoff,
        )
        .order_by(col(UsageAdmission.started_at))
        .limit(limit)
    ).all()


def sms_funding_status(session: Session, tenant_id: uuid.UUID) -> dict[str, Any] | None:
    policy = sms_funding_policy(session, tenant_id, allow_inactive=True)
    if policy is None:
        return None
    used, pending = committed_usage(
        session, tenant_id=tenant_id, metric=SMS_COST, since=month_start()
    )
    remaining = max(0, microusd(policy.included_monthly_usd) - used - pending)
    return {
        "included_usd": policy.included_monthly_usd,
        "consumed_usd": used / 1_000_000,
        "pending_usd": pending / 1_000_000,
        "remaining_usd": remaining / 1_000_000,
        "next_payer": "lodge" if remaining > 0 or policy.after_allowance == "bill" else "paused",
    }
