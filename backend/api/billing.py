"""A tenant's own billing (``/billing/self``) and the Stripe webhook.

The ``/self`` routes take no tenant parameter: the tenant is always the
caller's. The webhook takes no session either; Stripe authenticates each
delivery with the ``Stripe-Signature`` header over the exact request body.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Optional

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from backend.api.auth.dependencies import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.connectors.webhooks import read_bounded_body
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.auth.caller_tenant import caller_tenant_id
from backend.core.enterprise_hooks import request_public_origin
from backend.core.ops.audit_log import record_event
from backend.models.tenants.tenants import Tenant
from backend.modules.billing.plan_checkout import start_plan_checkout
from backend.modules.billing.plan_limits import is_self_serve, plan_limits
from backend.modules.billing.plans import (
    Interval,
    Plan,
    change_plan,
    set_cancel_at_period_end,
)
from backend.modules.billing.state import BillingState, set_spend_cap
from backend.modules.billing.stripe_api import BillingError, BillingNotConfigured, portal_url
from backend.modules.billing.summary import billing_status, billing_summary, tenant_invoices
from backend.modules.billing.webhook import WebhookSignatureError, process_event, verify_event
from backend.modules.metering.write_gate import BILLING_PAGE, WriteBlock

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/billing", tags=["billing"])


class BillingStatusRead(BaseModel):
    #: ``free``, ``starter``, ``growth`` or ``enterprise``. None without an organization.
    plan: Optional[str]
    billing_state: BillingState
    write_block: Optional[WriteBlock]
    grace_ends_at: Optional[datetime]
    #: When the Growth trial ends; None outside a trial.
    trial_ends_at: Optional[datetime] = None
    #: Whole days left in the trial, rounded up (0 once it has ended). None outside a trial.
    days_left: Optional[int] = None
    #: Whether the organization upgrades through Checkout from the in-app plan
    #: picker: on Free or the cardless Growth trial, and not billed through a
    #: marketplace.
    upgrade_offered: bool = False


class PlanOptionRead(BaseModel):
    plan: str
    name: str
    monthly_usd: int
    yearly_usd: int
    max_users: int
    #: None when the plan sets no project limit.
    max_projects: Optional[int]
    max_concurrent_jobs: Optional[int]
    compute_hours: int
    files_gib: int
    database_gib: int
    #: The plan features (``sso``, ``scim``, ``audit_log`` ...) the plan includes.
    features: list[str]


class CardRead(BaseModel):
    brand: Optional[str]
    last4: str
    exp_month: Optional[int]
    exp_year: Optional[int]


class DiscountRead(BaseModel):
    """A promotion on the plan's subscription, such as a Lodge Builders code."""

    name: str
    percent_off: Optional[float]
    amount_off_usd: Optional[float]
    #: None when the discount does not end.
    ends_at: Optional[datetime]


class PlanRead(BaseModel):
    plan: str
    billing_interval: Optional[str]
    fee_usd: Optional[int]
    current_period_end: Optional[datetime]
    cancel_at_period_end: bool
    canceled_at: Optional[datetime]
    data_deleted_after: Optional[datetime]
    plan_options: list[PlanOptionRead]
    plan_changes_enabled: bool


class PlanChange(BaseModel):
    plan: Plan
    interval: Interval


class UpgradeRead(BaseModel):
    #: The Stripe Checkout page that starts the plan.
    url: str


class UsageLineRead(BaseModel):
    metric: str
    unit: str
    included_units: float
    used_units: Optional[float]
    overage_units: float
    overage_usd_per_unit: Optional[float]
    amount_microusd: int


class LimitUsageRead(BaseModel):
    used: int
    #: None when the plan sets no limit.
    limit: Optional[int]


class PlanLimitsRead(BaseModel):
    users: LimitUsageRead
    projects: LimitUsageRead
    concurrent_jobs: LimitUsageRead


class OwnPlanLimitsRead(PlanLimitsRead):
    plan: str
    billing_state: BillingState
    #: Whether the limits come from a self-serve plan the organization can change.
    self_serve: bool


class BillingSummaryRead(BillingStatusRead, PlanRead):
    period_start: datetime
    period_end: datetime
    spend_cap_usd: Optional[Decimal]
    month_to_date_microusd: int
    estimated_total_microusd: int
    carried_microusd: int
    stripe_billed: bool
    #: ``microsoft`` when the plan is bought and billed through Microsoft Marketplace.
    marketplace: Optional[Literal["microsoft"]] = None
    stripe_enabled: bool
    has_card: bool
    #: The card the plan and usage are charged to; None when unknown or unreadable.
    card: Optional[CardRead]
    #: The promotion on the plan; None when there is none or it is unreadable.
    discount: Optional[DiscountRead]
    #: The next plan charge after the discount; None for a plan Lodge does not list.
    next_charge_usd: Optional[float]
    usage: list[UsageLineRead]
    limits: PlanLimitsRead


class SpendCapUpdate(BaseModel):
    """``None`` removes the cap; a self-serve organization then has no spend limit."""

    spend_cap_usd: Optional[Decimal] = Field(default=None, ge=0, le=1_000_000, decimal_places=2)


class InvoiceRead(BaseModel):
    id: uuid.UUID
    period_start: datetime
    period_end: datetime
    total_microusd: int
    payment_status: str
    hosted_invoice_url: Optional[str]
    paid_at: Optional[datetime]
    finalized_at: Optional[datetime]


class PortalRead(BaseModel):
    url: str


class WebhookReceipt(BaseModel):
    outcome: str


def _tenant(session: Session, tenant_id: uuid.UUID, *, for_update: bool = False) -> Tenant:
    tenant = session.get(Tenant, tenant_id, with_for_update=for_update)
    if tenant is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    return tenant


@router.get("/self", response_model=BillingSummaryRead)
def get_own_billing(
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> dict[str, Any]:
    """This month's usage against allowances, the estimate, the cap and the state."""
    with get_session() as session:
        return billing_summary(session, _tenant(session, caller_tenant_id(user)))


@router.get("/self/status", response_model=BillingStatusRead)
def get_own_billing_status(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
    """Whether the caller's organization is read-only for billing; every member may ask."""
    try:
        tenant_id = caller_tenant_id(user)
    except HTTPException:
        # A principal with no organization has no organization billing to report.
        return {
            "plan": None,
            "billing_state": "active",
            "write_block": None,
            "grace_ends_at": None,
            "trial_ends_at": None,
            "days_left": None,
        }
    with get_session() as session:
        return billing_status(_tenant(session, tenant_id))


@router.get("/self/limits", response_model=OwnPlanLimitsRead)
def get_own_plan_limits(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
    """Users, projects and jobs against the plan's limits; every member may ask.

    Shown where an addition can be refused (inviting, creating a project), so
    the limit is visible before the refusal. Counts only, no amounts.
    """
    with get_session() as session:
        tenant = _tenant(session, caller_tenant_id(user))
        return {
            "plan": tenant.plan,
            "billing_state": tenant.billing_state,
            "self_serve": is_self_serve(tenant),
            **plan_limits(session, tenant),
        }


@router.put("/self/spend-cap", response_model=BillingSummaryRead)
def put_own_spend_cap(
    body: SpendCapUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
) -> dict[str, Any]:
    """Set the monthly spend cap. Raising it above month to date lifts the gate at once."""
    with get_session() as session:
        tenant = _tenant(session, caller_tenant_id(user), for_update=True)
        _refuse_marketplace_billed(tenant)
        previous = tenant.spend_cap_usd
        set_spend_cap(session, tenant, body.spend_cap_usd)
        record_event(
            session=session,
            event_type="tenant.billing.spend_cap_changed",
            actor=user,
            target_type="tenant",
            target_id=str(tenant.id),
            required=True,
            defer_commit=True,
            details={
                "from": None if previous is None else str(previous),
                "to": None if body.spend_cap_usd is None else str(body.spend_cap_usd),
            },
        )
        session.commit()
        session.refresh(tenant)
        return billing_summary(session, tenant)


MARKETPLACE_BILLED = (
    "This organization's plan is billed through Microsoft Marketplace. "
    "Change or cancel it in the Azure portal."
)


def _refuse_marketplace_billed(tenant: Tenant) -> None:
    """Lodge's own plan, card and spend-cap actions do not apply to a Microsoft-billed plan."""
    if tenant.marketplace is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, MARKETPLACE_BILLED)


@contextmanager
def stripe_errors() -> Iterator[None]:
    """Turn a billing action's failure into the answer the billing page shows.

    An unconfigured Stripe is a 503, a refused action or a declined card a 409
    with its reason, and any other Stripe failure a 502 that asks to retry.
    """
    try:
        yield
    except BillingNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except BillingError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except stripe.CardError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, exc.user_message or "The card was declined"
        ) from exc
    except stripe.StripeError as exc:
        logger.exception("Stripe refused a billing action")
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Stripe did not complete the request. Try again in a few minutes.",
        ) from exc


def _plan_action(
    user: AuthUser, event_type: str, details: dict[str, Any], action: Any
) -> dict[str, Any]:
    """Run a Stripe plan action for the caller's organization, audit it, return the summary."""
    with get_session() as session:
        tenant = _tenant(session, caller_tenant_id(user), for_update=True)
        _refuse_marketplace_billed(tenant)
        previous = {"plan": tenant.plan, "interval": tenant.billing_interval}
        with stripe_errors():
            outcome = action(session, tenant)
        record_event(
            session=session,
            event_type=event_type,
            actor=user,
            target_type="tenant",
            target_id=str(tenant.id),
            required=True,
            defer_commit=True,
            details={"from": previous, **details, "outcome": outcome},
        )
        session.commit()
        session.refresh(tenant)
        return billing_summary(session, tenant)


@router.put("/self/plan", response_model=BillingSummaryRead)
def put_own_plan(
    body: PlanChange,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
) -> dict[str, Any]:
    """Switch between Starter and Growth, monthly and yearly. Stripe prorates the fee."""
    return _plan_action(
        user,
        "tenant.billing.plan_changed",
        {"to": {"plan": body.plan, "interval": body.interval}},
        lambda session, tenant: change_plan(session, tenant, body.plan, body.interval),
    )


@router.post("/self/upgrade", response_model=UpgradeRead)
def upgrade_own_plan(
    body: PlanChange,
    request: Request,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
) -> UpgradeRead:
    """Open Stripe Checkout to move a Free organization to Starter or Growth.

    Only for an organization with no plan subscription in force. The plan
    starts as soon as Checkout completes; the webhook links the subscription
    and puts the plan's allowances in force. Opening it is audited.
    """
    with get_session() as session:
        tenant = _tenant(session, caller_tenant_id(user), for_update=True)
        _refuse_marketplace_billed(tenant)
        origin = request_public_origin(request)
        if origin is None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "LODGE_FRONTEND_URL is not configured"
            )
        with stripe_errors():
            url = start_plan_checkout(session, tenant, body.plan, body.interval, origin=origin)
        record_event(
            session=session,
            event_type="tenant.billing.upgrade_started",
            actor=user,
            target_type="tenant",
            target_id=str(tenant.id),
            required=True,
            defer_commit=True,
            details={"from": tenant.plan, "to": {"plan": body.plan, "interval": body.interval}},
        )
        session.commit()
    return UpgradeRead(url=url)


@router.post("/self/plan/cancel", response_model=BillingSummaryRead)
def cancel_own_plan(
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
) -> dict[str, Any]:
    """Cancel at the end of the paid period."""
    return _plan_action(
        user,
        "tenant.billing.plan_cancel_scheduled",
        {},
        lambda session, tenant: set_cancel_at_period_end(session, tenant, True),
    )


@router.post("/self/plan/resume", response_model=BillingSummaryRead)
def resume_own_plan(
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
) -> dict[str, Any]:
    """Withdraw a scheduled cancellation so the plan renews as before."""
    return _plan_action(
        user,
        "tenant.billing.plan_cancel_withdrawn",
        {},
        lambda session, tenant: set_cancel_at_period_end(session, tenant, False),
    )


@router.get("/self/invoices", response_model=list[InvoiceRead])
def list_own_invoices(
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> list[Any]:
    """Finalized invoices, newest first, with Stripe's hosted page when charged."""
    with get_session() as session:
        return tenant_invoices(session, caller_tenant_id(user))


@router.post("/self/portal", response_model=PortalRead)
def open_own_billing_portal(
    request: Request,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
) -> PortalRead:
    """A Stripe customer portal session where the organization updates its card."""
    with get_session() as session:
        tenant = _tenant(session, caller_tenant_id(user))
        _refuse_marketplace_billed(tenant)
        origin = request_public_origin(request)
        if origin is None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "LODGE_FRONTEND_URL is not configured"
            )
        with stripe_errors():
            url = portal_url(tenant, return_url=f"{origin}{BILLING_PAGE}")
    return PortalRead(url=url)


def _process(payload: bytes, signature: Optional[str]) -> str:
    event = verify_event(payload, signature)
    with get_session() as session:
        outcome = process_event(session, event)
        session.commit()
    return outcome


@router.post("/stripe/webhook", response_model=WebhookReceipt)
async def receive_stripe_webhook(request: Request) -> WebhookReceipt:
    """Apply one Stripe event, once. A failure returns 5xx so Stripe redelivers it."""
    payload = await read_bounded_body(request)
    signature = request.headers.get("stripe-signature")
    try:
        outcome = await run_in_threadpool(lambda: _process(payload, signature))
    except BillingNotConfigured as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except WebhookSignatureError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Stripe signature") from exc
    return WebhookReceipt(outcome=outcome)
