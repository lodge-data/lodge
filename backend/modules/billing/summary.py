"""What a tenant sees on its Billing & Usage page: its plan, this month so far, its invoices."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlmodel import Session, col, select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.billing.plan_features import PLAN_FEATURE_KEYS, PLAN_FEATURES
from backend.modules.billing.plan_limits import plan_limits
from backend.modules.billing.plans import fee_usd, plan_changes_enabled
from backend.modules.billing.state import GRACE, RETENTION
from backend.modules.billing.stripe_api import card_on_file, plan_discount, stripe_enabled
from backend.modules.metering.invoices import CAPACITY_METRICS, _cents, rate_month
from backend.modules.metering.presets import GIB, HOUR_MS, PAID_PLAN_PRESETS, PlanPreset
from backend.modules.metering.write_gate import tenant_write_block

_USAGE_FIELDS = (
    "metric",
    "unit",
    "included_units",
    "used_units",
    "overage_units",
    "overage_usd_per_unit",
    "amount_microusd",
)


def _projected_microusd(line: dict[str, Any], fraction: Decimal) -> int:
    """The line's month-end amount if usage keeps its pace for the rest of the month.

    Counted usage scales with the share of the month still ahead. A capacity
    line is already a time-weighted average, so it is its own estimate, and a
    subscription is a fixed amount.
    """
    if fraction <= 0 or not line.get("billed"):
        return int(line["amount_microusd"])
    if line["kind"] in ("ai", "sms"):
        used = Decimal(line["used_microusd"]) / fraction
        overage = max(Decimal(0), used - Decimal(line["included_microusd"]))
        return _cents(overage / 1_000_000)
    if line["kind"] != "usage" or line["used_units"] is None:
        return int(line["amount_microusd"])
    used = Decimal(str(line["used_units"]))
    if line["metric"] not in CAPACITY_METRICS:
        used = used / fraction
    overage = max(Decimal(0), used - Decimal(str(line["included_units"])))
    return _cents(overage * Decimal(str(line["overage_usd_per_unit"] or 0)))


def billing_summary(
    session: Session, tenant: Tenant, *, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    rated = rate_month(session, tenant, now, now=now)
    elapsed = (now - rated.period_start).total_seconds()
    length = (rated.period_end - rated.period_start).total_seconds()
    fraction = Decimal(str(max(0.0, min(1.0, elapsed / length))))
    usage = [line for line in rated.lines if line["kind"] == "usage"]
    estimated = sum(_projected_microusd(line, fraction) for line in rated.lines)
    carried = sum(
        session.exec(
            select(TenantInvoice.total_microusd).where(
                TenantInvoice.tenant_id == tenant.id,
                TenantInvoice.payment_status == "deferred",
            )
        ).all()
    )
    return {
        **billing_status(tenant, now=now),
        "period_start": rated.period_start,
        "period_end": rated.period_end,
        "spend_cap_usd": tenant.spend_cap_usd,
        "month_to_date_microusd": rated.total_microusd,
        "estimated_total_microusd": estimated,
        "carried_microusd": int(carried),
        "stripe_billed": bool(tenant.stripe_customer_id),
        "marketplace": tenant.marketplace,
        "stripe_enabled": stripe_enabled(),
        "has_card": bool(tenant.card_fingerprint),
        "card": card_on_file(tenant),
        "usage": [{key: line[key] for key in _USAGE_FIELDS} for line in usage],
        **plan_summary(tenant),
        **plan_charge(tenant, plan_discount(tenant)),
        "limits": plan_limits(session, tenant),
    }


def plan_charge(tenant: Tenant, discount: dict[str, Any] | None) -> dict[str, Any]:
    """The discount on the plan and what the next plan charge comes to with it.

    The next charge is at the trial end while trialing, else at the renewal.
    A discount that ends before that charge does not lower it.
    """
    fee = fee_usd(tenant.plan, tenant.billing_interval)
    charge_at = (
        tenant.trial_ends_at if tenant.billing_state == "trialing" else tenant.current_period_end
    )
    next_charge: float | None = fee
    if fee is not None and discount is not None:
        ends_at = discount["ends_at"]
        if ends_at is None or charge_at is None or ends_at > charge_at:
            if discount["percent_off"]:
                next_charge = round(fee * (100 - discount["percent_off"]) / 100, 2)
            elif discount["amount_off_usd"]:
                next_charge = max(0.0, round(fee - discount["amount_off_usd"], 2))
    return {"discount": discount, "next_charge_usd": next_charge}


def plan_option(preset: PlanPreset) -> dict[str, Any]:
    """One plan as the plan cards compare it: price, limits, allowances and features."""
    allowances = {a.metric: a.limit for a in preset.resources.allowances}
    included = PLAN_FEATURES.get(preset.key, frozenset())
    return {
        "plan": preset.key,
        "name": preset.name,
        "monthly_usd": preset.monthly_price_usd,
        "yearly_usd": preset.yearly_price_usd,
        "max_users": preset.max_users,
        "max_projects": preset.max_projects,
        "max_concurrent_jobs": preset.resources.max_concurrent_jobs,
        "compute_hours": round(allowances["compute_ms"] / HOUR_MS),
        "files_gib": round(allowances["storage_bytes"] / GIB),
        "database_gib": round(allowances["database_bytes"] / GIB),
        "features": [key for key in PLAN_FEATURE_KEYS if key in included],
    }


def plan_summary(tenant: Tenant) -> dict[str, Any]:
    """The plan card: plan, interval, fee, renewal and deletion dates, and the plans to move to.

    ``plan_options`` lists the paid plans: Free's allowances show in ``usage``
    and ``limits``, and an upgrade moves to one of these.
    """
    return {
        "plan": tenant.plan,
        "billing_interval": tenant.billing_interval,
        "fee_usd": fee_usd(tenant.plan, tenant.billing_interval),
        "current_period_end": tenant.current_period_end,
        "cancel_at_period_end": tenant.cancel_at_period_end,
        "canceled_at": tenant.canceled_at,
        "data_deleted_after": (
            tenant.canceled_at + RETENTION
            if tenant.billing_state == "canceled" and tenant.canceled_at
            else None
        ),
        "plan_options": [plan_option(preset) for preset in PAID_PLAN_PRESETS.values()],
        "plan_changes_enabled": bool(
            stripe_enabled()
            and plan_changes_enabled()
            and tenant.billing_state != "canceled"
            and (tenant.stripe_subscription_id or _can_open_upgrade(tenant))
        ),
    }


def tenant_invoices(session: Session, tenant_id: Any) -> list[TenantInvoice]:
    return list(
        session.exec(
            select(TenantInvoice)
            .where(TenantInvoice.tenant_id == tenant_id, TenantInvoice.status == "finalized")
            .order_by(col(TenantInvoice.period_start).desc())
        ).all()
    )


def billing_status(tenant: Tenant, *, now: datetime | None = None) -> dict[str, Any]:
    """The banner every member of a tenant sees: plan, state and what it means, no amounts."""
    now = now or datetime.now(timezone.utc)
    grace_ends = (
        tenant.billing_state_changed_at + GRACE
        if tenant.billing_state == "past_due" and tenant.billing_state_changed_at
        else None
    )
    trial_ends_at, days_left = trial_countdown(tenant, now=now)
    return {
        "plan": tenant.plan,
        "billing_state": tenant.billing_state,
        "write_block": tenant_write_block(tenant, now),
        "grace_ends_at": grace_ends,
        "trial_ends_at": trial_ends_at,
        "days_left": days_left,
        "upgrade_offered": _can_open_upgrade(tenant),
    }


def _can_open_upgrade(tenant: Tenant) -> bool:
    """A Free organization or a cardless Growth trial can pay for a plan in Checkout."""
    return tenant.marketplace is None and (tenant.plan == "free" or tenant.on_growth_trial)


def trial_countdown(tenant: Tenant, *, now: datetime) -> tuple[datetime | None, int | None]:
    """When a running trial ends and the whole days left in it, rounded up.

    The last day counts as 1 and an end already passed (the daily sweep
    has not moved the organization to Free yet) as 0. Both are None outside
    a cardless Growth trial: a trial Stripe runs on a subscription converts
    to its paid plan instead of moving to Free, so it gets no countdown.
    """
    if not tenant.on_growth_trial or tenant.trial_ends_at is None:
        return None, None
    remaining = (tenant.trial_ends_at - now).total_seconds() / 86_400
    return tenant.trial_ends_at, max(0, math.ceil(remaining))
