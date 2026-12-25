"""Whether a tenant may write right now, and the 402 it gets when it may not.

A tenant becomes read-only for one of three billing reasons: an unpaid
invoice outlasted its grace period (``billing_restricted``), this month's
rated usage reached the tenant's spend cap (``spend_cap_reached``), or its
plan subscription ended (``subscription_canceled``; the data is kept 30 days
for export, then deleted). Every write path (HTTP admission, worker jobs,
model inference, realtime collaboration) asks this module, so the reasons,
their wording and the cap arithmetic live in one place.

A Free organization, or one on a cardless Growth trial, that used up one of
its hard allowances is not read-only, but that kind of work is refused with
``free_limit_reached``. It gets a 402 naming the resource, the billing page
(upgrading lifts it) and, for AI, the AI settings page (its own key takes
over). Only the message differs between Free and the trial.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal, get_args

from fastapi import HTTPException
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant
from backend.modules.metering.policy import FREE_LIMIT_REACHED, TRIAL_LIMIT_REACHED

WriteBlock = Literal["billing_restricted", "spend_cap_reached", "subscription_canceled"]
BILLING_BLOCKS: frozenset[str] = frozenset(get_args(WriteBlock))
#: Every read-only refusal answered with 402 and a link to the billing page.
BILLING_REFUSALS: frozenset[str] = BILLING_BLOCKS
BILLING_PAGE = "/admin/billing-usage"
AI_SETTINGS_PAGE = "/admin/ai"

FreeResource = Literal["ai", "compute", "storage", "egress", "projects", "users"]
#: The Free plan resource each metered allowance counts toward.
FREE_RESOURCE_OF_METRIC: dict[str, FreeResource] = {
    "ai_cost_microusd": "ai",
    "compute_ms": "compute",
    "cpu_ms": "compute",
    "storage_bytes": "storage",
    "database_bytes": "storage",
    "egress_bytes": "egress",
}
FREE_LIMIT_MESSAGES: dict[str, str] = {
    "ai": (
        "Your free workspace used this month's AI. "
        "Connect your own AI key or upgrade to keep going."
    ),
    "compute": (
        "Your free workspace used this month's computing time. "
        "Upgrade to keep going, or wait for next month's allowance."
    ),
    "storage": (
        "Your free workspace is out of storage. "
        "Upgrade for more room, or delete files you no longer need."
    ),
    "egress": (
        "Your free workspace used this month's data transfer. "
        "Upgrade to keep going, or wait for next month's allowance."
    ),
    "projects": "Your free workspace has all the projects it includes. Upgrade to add more.",
    "users": "Your free workspace has all the people it includes. Upgrade to add more.",
}
#: The same refusals during a cardless Growth trial, where upgrading also lifts them.
TRIAL_LIMIT_MESSAGES: dict[str, str] = {
    "ai": (
        "Your Growth trial used this month's AI. "
        "Connect your own AI key or choose a plan to keep going."
    ),
    "compute": (
        "Your Growth trial used this month's computing time. "
        "Choose a plan to keep going, or wait for next month's allowance."
    ),
    "storage": (
        "Your Growth trial is out of storage. "
        "Choose a plan for more room, or delete files you no longer need."
    ),
    "egress": (
        "Your Growth trial used this month's data transfer. "
        "Choose a plan to keep going, or wait for next month's allowance."
    ),
    "projects": "Your Growth trial has all the projects it includes. Choose a plan to add more.",
    "users": "Your Growth trial has all the people it includes. Choose a plan to add more.",
}
BILLING_MESSAGES: dict[str, str] = {
    "billing_restricted": (
        "This organization is read-only until billing is resolved. "
        "An administrator can update the payment method in Billing & Usage."
    ),
    "spend_cap_reached": (
        "This organization reached its monthly spend cap and is read-only. "
        "An administrator can raise the cap in Billing & Usage."
    ),
    "subscription_canceled": (
        "This organization's plan has ended, so it is read-only. "
        "Its data stays available to export for 30 days after the plan ended."
    ),
}


def cap_microusd(tenant: Tenant) -> int | None:
    if tenant.spend_cap_usd is None:
        return None
    return int(Decimal(tenant.spend_cap_usd) * 1_000_000)


def month_to_date(tenant: Tenant, now: datetime | None = None) -> int | None:
    """The stored month-to-date amount, or None when it is from an earlier month."""
    if tenant.month_to_date_at is None or tenant.month_to_date_microusd is None:
        return None
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start = datetime(moment.year, moment.month, 1, tzinfo=timezone.utc)
    return tenant.month_to_date_microusd if tenant.month_to_date_at >= start else None


def spend_cap_reached(tenant: Tenant, now: datetime | None = None) -> bool:
    cap = cap_microusd(tenant)
    spent = month_to_date(tenant, now)
    return cap is not None and spent is not None and spent >= cap


def tenant_write_block(tenant: Tenant, now: datetime | None = None) -> WriteBlock | None:
    """Why this tenant may only read right now, or None when it may write."""
    if tenant.billing_state == "restricted":
        return "billing_restricted"
    if tenant.billing_state == "canceled":
        return "subscription_canceled"
    if spend_cap_reached(tenant, now):
        return "spend_cap_reached"
    return None


def write_block(session: Session, tenant_id: uuid.UUID | None) -> WriteBlock | None:
    """``tenant_write_block`` by id; the deployment scope and a missing tenant are never blocked."""
    if tenant_id is None:
        return None
    tenant = session.get(Tenant, tenant_id)
    return tenant_write_block(tenant) if tenant is not None else None


def free_resource(metric: str) -> FreeResource:
    """The Free plan resource ``metric`` counts toward; unknown metrics count as compute."""
    return FREE_RESOURCE_OF_METRIC.get(metric, "compute")


def free_limit_message(resource: FreeResource, *, trial: bool = False) -> str:
    """What ran out and what lifts it, worded for Free or for a Growth trial."""
    return (TRIAL_LIMIT_MESSAGES if trial else FREE_LIMIT_MESSAGES)[resource]


def free_limit_detail(
    resource: FreeResource, *, trial: bool = False, **extra: object
) -> dict[str, object]:
    """The body of a Free (or Growth trial) organization's 402.

    It names what ran out and the pages that lift it.
    """
    detail: dict[str, object] = {
        "code": FREE_LIMIT_REACHED,
        "resource": resource,
        "message": free_limit_message(resource, trial=trial),
        "billing_url": BILLING_PAGE,
    }
    if resource == "ai":
        detail["ai_settings_url"] = AI_SETTINGS_PAGE
    return {**detail, **extra}


def free_limit_refusal(
    resource: FreeResource, *, trial: bool = False, **extra: object
) -> HTTPException:
    """The 402 for work past one of the Free plan's (or a Growth trial's) hard allowances."""
    return HTTPException(status_code=402, detail=free_limit_detail(resource, trial=trial, **extra))


def hard_limit_refusal(reason: str, metric: str) -> HTTPException:
    """The 402 for an admission refusal in ``policy.HARD_PLAN_LIMITS``."""
    return free_limit_refusal(free_resource(metric), trial=reason == TRIAL_LIMIT_REACHED)


def hard_limit_message(reason: str, metric: str) -> str:
    """The message of an admission refusal in ``policy.HARD_PLAN_LIMITS``."""
    return free_limit_message(free_resource(metric), trial=reason == TRIAL_LIMIT_REACHED)


def billing_refusal(reason: str) -> HTTPException:
    """The 402 for a write a read-only tenant may not make."""
    return HTTPException(
        status_code=402,
        detail={
            "code": reason,
            "message": BILLING_MESSAGES[reason],
            "billing_url": BILLING_PAGE,
        },
    )


def ensure_tenant_writable(session: Session, tenant_id: uuid.UUID | None) -> None:
    """Refuse a write that reaches a route without request admission's gate.

    Collaboration writes are persisted by the realtime service and authorized
    by a session token, so the route checks the tenant itself.
    """
    block = write_block(session, tenant_id)
    if block is not None:
        raise billing_refusal(block)
