"""Rate a tenant's month of usage into an invoice.

The ledger is ``usage_admissions``: every settled admission carries the actual
quantity and the time it started, so a month is exactly the admissions that
started inside it. The current-window counters in ``usage_balances`` are not
used, because they drop work that settles after a month boundary. Capacity
metrics are billed on the time-weighted average of their gauge samples, not on
the last sample.

A draft can be regenerated until it is finalized. Finalization refuses while a
priced metric still has unsettled reservations or has no gauge samples, since
either would make the invoice understate or invent usage.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.base import utcnow
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.models.usage.billing import TenantInvoice
from backend.models.usage.events import UsageEvent
from backend.modules.analytics import events as analytics_events
from backend.modules.metering.ai_funding import AI_COST, microusd
from backend.modules.metering.policy import (
    BILLING_UNITS,
    AIFundingPolicy,
    BillingPolicy,
    ResourceAllowance,
    ResourcePolicy,
    SMSFundingPolicy,
)
from backend.modules.metering.sms_funding import SMS_COST

CAPACITY_METRICS = frozenset({"storage_bytes", "database_bytes"})
_CENT = 10_000  # micro-USD


class InvoiceError(ValueError):
    """The invoice cannot be generated or finalized in its current state."""


@dataclass(frozen=True)
class RatedMonth:
    tenant_id: uuid.UUID
    period_start: datetime
    period_end: datetime
    lines: list[dict[str, Any]]
    unsettled: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_microusd(self) -> int:
        return sum(int(line["amount_microusd"]) for line in self.lines)


def month_bounds(moment: datetime) -> tuple[datetime, datetime]:
    moment = moment.astimezone(timezone.utc)
    start = datetime(moment.year, moment.month, 1, tzinfo=timezone.utc)
    end = datetime(
        moment.year + (moment.month == 12), moment.month % 12 + 1, 1, tzinfo=timezone.utc
    )
    return start, end


def previous_month(now: datetime) -> datetime:
    """The first instant of the month before ``now``'s, in UTC."""
    return month_bounds(month_bounds(now)[0] - timedelta(days=1))[0]


def _cents(usd: Decimal) -> int:
    """Whole cents, expressed in micro-USD."""
    return int(usd.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) * 100) * _CENT


def tenant_policies(
    tenant: Tenant,
) -> tuple[ResourcePolicy | None, AIFundingPolicy | None, BillingPolicy | None]:
    raw = tenant.settings_json or {}
    return (
        ResourcePolicy.model_validate(raw["resources"]) if raw.get("resources") else None,
        AIFundingPolicy.model_validate(raw["ai_funding"]) if raw.get("ai_funding") else None,
        BillingPolicy.model_validate(raw["billing"]) if raw.get("billing") else None,
    )


def sms_policy(tenant: Tenant) -> SMSFundingPolicy | None:
    raw = (tenant.settings_json or {}).get("sms_funding")
    return SMSFundingPolicy.model_validate(raw) if raw is not None else None


def is_billable(tenant: Tenant) -> bool:
    resources, funding, billing = tenant_policies(tenant)
    sms = sms_policy(tenant)
    return bool(
        billing is not None
        or (funding is not None and funding.after_allowance == "bill")
        or (sms is not None and sms.after_allowance == "bill")
        or (resources is not None and any(a.billed for a in resources.allowances))
    )


def _settled(
    session: Session, tenant_id: uuid.UUID, metric: str, start: datetime, end: datetime
) -> int:
    total = session.exec(
        select(func.coalesce(func.sum(col(UsageAdmission.actual)), 0)).where(
            UsageAdmission.tenant_id == tenant_id,
            UsageAdmission.metric == metric,
            UsageAdmission.payer == "lodge",
            UsageAdmission.started_at >= start,
            UsageAdmission.started_at < end,
            col(UsageAdmission.actual).is_not(None),
        )
    ).one()
    return int(total or 0)


def _pending(
    session: Session, tenant_id: uuid.UUID, start: datetime, end: datetime
) -> dict[str, tuple[int, int]]:
    rows = session.exec(
        select(
            UsageAdmission.metric,
            func.count(),
            func.coalesce(func.sum(UsageAdmission.reserved), 0),
        )
        .where(
            UsageAdmission.tenant_id == tenant_id,
            UsageAdmission.payer == "lodge",
            UsageAdmission.started_at >= start,
            UsageAdmission.started_at < end,
            col(UsageAdmission.actual).is_(None),
        )
        .group_by(UsageAdmission.metric)
    ).all()
    return {metric: (int(count), int(reserved)) for metric, count, reserved in rows}


def time_weighted_average(
    session: Session, tenant_id: uuid.UUID, metric: str, start: datetime, end: datetime
) -> tuple[int | None, int]:
    """Average gauge value over ``[start, end)`` and the number of samples read.

    Each sample holds until the next one; the last sample before ``start``
    covers the start of the window. ``None`` means no sample covers any of it.
    """
    carried = session.exec(
        select(UsageEvent.emitted_at, UsageEvent.quantity)
        .where(
            UsageEvent.tenant_id == tenant_id,
            UsageEvent.metric == metric,
            UsageEvent.emitted_at < start,
        )
        .order_by(col(UsageEvent.emitted_at).desc())
        .limit(1)
    ).first()
    samples = session.exec(
        select(UsageEvent.emitted_at, UsageEvent.quantity)
        .where(
            UsageEvent.tenant_id == tenant_id,
            UsageEvent.metric == metric,
            UsageEvent.emitted_at >= start,
            UsageEvent.emitted_at < end,
        )
        .order_by(col(UsageEvent.emitted_at))
    ).all()
    points = ([(start, carried[1])] if carried else []) + [(at, value) for at, value in samples]
    if not points:
        return None, 0
    weighted = Decimal(0)
    covered = Decimal(0)
    for index, (at, value) in enumerate(points):
        until = points[index + 1][0] if index + 1 < len(points) else end
        seconds = Decimal(str(max(0.0, (until - max(at, start)).total_seconds())))
        weighted += seconds * value
        covered += seconds
    return (int(weighted / covered) if covered else None), len(samples)


def _usage_line(
    allowance: ResourceAllowance, used: int | None, *, samples: int | None = None
) -> dict[str, Any]:
    unit_label, unit_size = BILLING_UNITS[allowance.metric]
    overage = max(0, (used or 0) - allowance.limit)
    overage_units = Decimal(overage) / unit_size
    rate = Decimal(str(allowance.overage_usd_per_unit or 0))
    line = {
        "kind": "usage",
        "metric": allowance.metric,
        "unit": unit_label,
        "included_units": float(Decimal(allowance.limit) / unit_size),
        "used_units": None if used is None else float(Decimal(used) / unit_size),
        "overage_units": float(overage_units),
        "overage_usd_per_unit": allowance.overage_usd_per_unit,
        "amount_microusd": _cents(overage_units * rate) if allowance.billed else 0,
        "billed": allowance.billed,
        "included": allowance.limit,
        "used": used,
    }
    if samples is not None:
        line["samples"] = samples
    return line


def _ai_used(session: Session, tenant_id: uuid.UUID, start: datetime, end: datetime) -> int:
    from backend.models.usage.token_usage import TokenUsage

    legacy = session.exec(
        select(func.coalesce(func.sum(func.greatest(TokenUsage.total_cost_usd, 0)), 0)).where(
            TokenUsage.tenant_id == tenant_id,
            TokenUsage.created_at >= start,
            TokenUsage.created_at < end,
            TokenUsage.payer == "lodge",
            col(TokenUsage.admission_id).is_(None),
        )
    ).one()
    return _settled(session, tenant_id, AI_COST, start, end) + microusd(legacy)


def rate_month(
    session: Session, tenant: Tenant, period_start: datetime, *, now: datetime | None = None
) -> RatedMonth:
    start, end = month_bounds(period_start)
    window_end = min(end, now or datetime.now(timezone.utc))
    resources, funding, billing = tenant_policies(tenant)
    lines: list[dict[str, Any]] = []
    blockers: list[dict[str, Any]] = []
    if billing is not None:
        lines.append(
            {
                "kind": "subscription",
                "description": "Monthly subscription",
                "amount_microusd": _cents(Decimal(str(billing.monthly_price_usd))),
            }
        )
    pending = _pending(session, tenant.id, start, end)
    priced: set[str] = set()
    for allowance in resources.allowances if resources else []:
        if allowance.period not in {"monthly", "total"}:
            continue
        if allowance.metric in CAPACITY_METRICS:
            used, samples = time_weighted_average(
                session, tenant.id, allowance.metric, start, window_end
            )
            lines.append(_usage_line(allowance, used, samples=samples))
            if allowance.billed and used is None:
                blockers.append({"metric": allowance.metric, "reason": "no_samples"})
        else:
            used = _settled(session, tenant.id, allowance.metric, start, end)
            lines.append(_usage_line(allowance, used))
        if allowance.billed:
            priced.add(allowance.metric)
    if funding is not None:
        included = microusd(funding.included_monthly_usd)
        used = _ai_used(session, tenant.id, start, end)
        overage = max(0, used - included) if funding.after_allowance == "bill" else 0
        lines.append(
            {
                "kind": "ai",
                "metric": AI_COST,
                "unit": "USD at cost",
                "included_microusd": included,
                "used_microusd": used,
                "overage_microusd": overage,
                "amount_microusd": _cents(Decimal(overage) / 1_000_000),
                "billed": funding.after_allowance == "bill",
            }
        )
        if funding.after_allowance == "bill":
            priced.add(AI_COST)
    sms = sms_policy(tenant)
    if sms is not None:
        included = microusd(sms.included_monthly_usd)
        used = _settled(session, tenant.id, SMS_COST, start, end)
        overage = max(0, used - included) if sms.after_allowance == "bill" else 0
        lines.append(
            {
                "kind": "sms",
                "metric": SMS_COST,
                "unit": "USD at cost",
                "included_microusd": included,
                "used_microusd": used,
                "overage_microusd": overage,
                "amount_microusd": _cents(Decimal(overage) / 1_000_000),
                "billed": sms.after_allowance == "bill",
            }
        )
        if sms.after_allowance == "bill":
            priced.add(SMS_COST)
    for metric, (count, reserved) in sorted(pending.items()):
        if metric in priced:
            blockers.append(
                {"metric": metric, "reason": "unsettled", "count": count, "reserved": reserved}
            )
    return RatedMonth(tenant.id, start, end, lines, blockers)


def _locked_invoice(
    session: Session, tenant_id: uuid.UUID, period_start: datetime
) -> TenantInvoice | None:
    return session.exec(
        select(TenantInvoice)
        .where(TenantInvoice.tenant_id == tenant_id, TenantInvoice.period_start == period_start)
        .with_for_update()
    ).first()


def _rerate(
    session: Session,
    tenant: Tenant,
    invoice: TenantInvoice | None,
    start: datetime,
    *,
    period_end: datetime,
    now: datetime,
) -> TenantInvoice:
    """Rate the month into ``invoice`` (a new row when None) and flush it."""
    rated = rate_month(session, tenant, start, now=now)
    if invoice is None:
        invoice = TenantInvoice(
            tenant_id=tenant.id,
            period_start=start,
            period_end=period_end,
            total_microusd=rated.total_microusd,
            lines=rated.lines,
        )
    invoice.period_end = period_end
    invoice.lines = rated.lines
    invoice.unsettled = rated.unsettled
    invoice.total_microusd = rated.total_microusd
    invoice.generated_at = utcnow()
    session.add(invoice)
    session.flush()
    return invoice


def refresh_draft(
    session: Session, tenant_id: uuid.UUID, period_start: datetime, *, now: datetime | None = None
) -> TenantInvoice:
    """Create or recompute the draft invoice for a closed month."""
    now = now or datetime.now(timezone.utc)
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise InvoiceError("Tenant not found")
    start, end = month_bounds(period_start)
    if end > now:
        raise InvoiceError("The month has not ended; use the preview instead")
    invoice = _locked_invoice(session, tenant_id, start)
    if invoice is not None and invoice.status == "finalized":
        raise InvoiceError("This month's invoice is already finalized")
    return _rerate(session, tenant, invoice, start, period_end=end, now=now)


def finalize(session: Session, invoice_id: uuid.UUID, *, operator: str) -> TenantInvoice:
    """Recompute the draft one last time and freeze it."""
    invoice = session.exec(
        select(TenantInvoice).where(TenantInvoice.id == invoice_id).with_for_update()
    ).first()
    if invoice is None:
        raise InvoiceError("Invoice not found")
    if invoice.status == "finalized":
        return invoice
    invoice = refresh_draft(session, invoice.tenant_id, invoice.period_start)
    if invoice.unsettled:
        raise InvoiceError(
            "Priced usage is unsettled or unsampled: "
            + ", ".join(f"{b['metric']} ({b['reason']})" for b in invoice.unsettled)
        )
    _freeze(session, invoice, operator)
    return invoice


def finalize_at_deletion(
    session: Session,
    tenant_id: uuid.UUID,
    period_start: datetime,
    *,
    now: datetime,
    operator: str,
) -> tuple[TenantInvoice, str | None]:
    """Rate and freeze a month of a tenant being deleted, ending it at ``now``.

    A deleted tenant cannot wait for unsettled usage or a missing gauge
    sample, so this month is frozen with what has settled: such usage is left
    off and listed in ``unsettled``. The invoice can understate what was
    used, never invent it. A month already finalized is returned unchanged.

    Runs inside the caller's transaction and does not commit; returns the
    invoice and its audit event's id (None when it was already finalized),
    which the caller delivers after committing.
    """
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise InvoiceError("Tenant not found")
    start, end = month_bounds(period_start)
    invoice = _locked_invoice(session, tenant_id, start)
    if invoice is not None and invoice.status == "finalized":
        return invoice, None
    invoice = _rerate(session, tenant, invoice, start, period_end=min(end, now), now=now)
    return invoice, _freeze(session, invoice, operator, defer_commit=True)


def _freeze(
    session: Session, invoice: TenantInvoice, operator: str, *, defer_commit: bool = False
) -> str | None:
    """Finalize ``invoice`` and audit it; commits unless ``defer_commit``.

    With ``defer_commit`` the audit event's id is returned for the caller to
    deliver once it commits.
    """
    invoice.status = "finalized"
    invoice.finalized_at = utcnow()
    invoice.finalized_by = operator
    session.add(invoice)
    analytics_events.invoice_finalized(
        tenant_id=invoice.tenant_id,
        invoice_id=invoice.id,
        amount_microusd=max(invoice.total_microusd, 0),
        session=session,
    )
    with tenant_scope(invoice.tenant_id):
        event_id = record_event(
            session=session,
            event_type="admin.invoice.finalize",
            actor_email=operator,
            target_type="tenant_invoice",
            target_id=str(invoice.id),
            required=True,
            details={
                "period_start": invoice.period_start.isoformat(),
                "total_microusd": invoice.total_microusd,
            },
            defer_commit=defer_commit,
        )
    session.flush()
    return event_id


def draft_closed_months(session: Session, *, now: datetime | None = None) -> list[TenantInvoice]:
    """Draft last month's invoice for every billable tenant that lacks one."""
    now = now or datetime.now(timezone.utc)
    previous = previous_month(now)
    existing = set(
        session.exec(
            select(TenantInvoice.tenant_id).where(TenantInvoice.period_start == previous)
        ).all()
    )
    drafted = []
    for tenant in session.exec(select(Tenant).where(Tenant.status == "active")).all():
        if tenant.id in existing or not is_billable(tenant):
            continue
        drafted.append(refresh_draft(session, tenant.id, previous, now=now))
    return drafted


def invoice_csv(invoice: TenantInvoice) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        ["kind", "metric", "unit", "included", "used", "overage", "rate_usd", "amount_usd"]
    )
    for line in invoice.lines:
        if line["kind"] in ("ai", "sms"):
            included, used, overage = (
                Decimal(line[key]) / 1_000_000
                for key in ("included_microusd", "used_microusd", "overage_microusd")
            )
            row = [line["kind"], line["metric"], line["unit"], included, used, overage, "at cost"]
        elif line["kind"] == "usage":
            row = [
                "usage",
                line["metric"],
                line["unit"],
                line["included_units"],
                line["used_units"],
                line["overage_units"],
                line["overage_usd_per_unit"],
            ]
        else:
            row = [line["kind"], "", line.get("description", ""), "", "", "", ""]
        writer.writerow([*row, Decimal(line["amount_microusd"]) / 1_000_000])
    writer.writerow(["total", "", "", "", "", "", "", Decimal(invoice.total_microusd) / 1_000_000])
    return out.getvalue()
