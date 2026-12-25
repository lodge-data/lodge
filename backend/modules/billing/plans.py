"""Self-serve plans: the platform-fee subscription and the plan it puts in force.

The fee for Starter or Growth is a Stripe subscription on one of four prices
(each plan monthly or yearly). A Free organization upgrades through Stripe
Checkout (``plan_checkout.start_plan_checkout``) and the plan starts at once, with no
trial. Stripe owns renewals, proration on a plan change, retries and receipts.
Lodge mirrors the subscription on the tenant (plan, interval, paid period end,
cancellation) and applies the plan's preset to the tenant's settings.

Every sync re-reads the subscription from Stripe instead of trusting the
event payload, so webhooks delivered out of order, replays and the daily
reconciliation all converge on Stripe's current state.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, get_args

from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.tenants.tenants import Tenant
from backend.modules.analytics import events as analytics_events
from backend.modules.billing.state import (
    BillingState,
    has_failed_usage_invoice,
    set_billing_state,
)
from backend.modules.billing.stripe_api import (
    BillingError,
    BillingNotConfigured,
    as_dict,
    attach_default_card,
    stripe_client,
    stripe_time,
    tenant_for_customer,
)
from backend.modules.metering.presets import (
    DEFAULT_SPEND_CAP_USD,
    PAID_PLAN_PRESETS,
    PLAN_PRESETS,
    PlanPreset,
)

logger = logging.getLogger(__name__)

Plan = Literal["starter", "growth"]
Interval = Literal["month", "year"]
PLANS: tuple[str, ...] = get_args(Plan)
INTERVALS: tuple[str, ...] = get_args(Interval)

#: Stripe subscription statuses Lodge reads as a plan that ended.
_ENDED = frozenset({"canceled", "incomplete_expired"})


def _price_settings() -> dict[tuple[str, str], str]:
    return {
        ("starter", "month"): settings.stripe_price_starter_month,
        ("starter", "year"): settings.stripe_price_starter_year,
        ("growth", "month"): settings.stripe_price_growth_month,
        ("growth", "year"): settings.stripe_price_growth_year,
    }


def plan_changes_enabled() -> bool:
    """Whether every plan price is configured, so any switch can be made."""
    return all(_price_settings().values())


def price_for(plan: str, interval: str) -> str:
    price = _price_settings().get((plan, interval))
    if not price:
        raise BillingNotConfigured(
            f"LODGE_STRIPE_PRICE_{plan.upper()}_{interval.upper()} is not set"
        )
    return price


def plan_for_price(price_id: str | None) -> tuple[str, str] | None:
    """The (plan, interval) a configured Stripe price bills, or None."""
    for key, configured in _price_settings().items():
        if configured and configured == price_id:
            return key
    return None


def fee_usd(plan: str, interval: str | None) -> int | None:
    """The plan's platform fee for one interval; None for a plan Lodge does not list."""
    preset = PLAN_PRESETS.get(plan)
    if preset is None or interval not in INTERVALS:
        return None
    return preset.yearly_price_usd if interval == "year" else preset.monthly_price_usd


def plan_name(plan: str) -> str:
    preset = PLAN_PRESETS.get(plan)
    return preset.name if preset is not None else plan.title()


def apply_plan(session: Session, tenant: Tenant, plan: str) -> None:
    """Put the paid ``plan``'s preset in force.

    Rewrites only the keys a plan owns (AI funding, resources, seat and
    project caps). AI funding a self-serve organization already has (Free's
    monthly AI credit, a grant) carries over. The first time a tenant enters
    a paid plan it gets the default spend cap, which its administrators can
    change later.
    """
    preset: PlanPreset = PAID_PLAN_PRESETS[plan]
    if tenant.plan not in PAID_PLAN_PRESETS and tenant.spend_cap_usd is None:
        tenant.spend_cap_usd = DEFAULT_SPEND_CAP_USD
    put_preset_in_force(session, tenant, plan, preset, preserve_funding=tenant.plan in PLAN_PRESETS)


def put_preset_in_force(
    session: Session,
    tenant: Tenant,
    plan: str,
    preset: PlanPreset,
    *,
    preserve_funding: bool = False,
) -> None:
    """Retain grants and revocations across Stripe renewals and plan switches."""
    settings = tenant.settings_json or {}
    changes = preset.tenant_settings()
    if preserve_funding and settings.get("ai_funding"):
        del changes["ai_funding"]
    tenant.plan = plan
    tenant.settings_json = {**settings, **changes}
    session.add(tenant)


def _state_for(session: Session, tenant: Tenant, status: str) -> BillingState:
    """The billing state a subscription status means for this tenant.

    A failed usage invoice keeps a paid-up subscription's tenant past due (or
    restricted), and a restriction already reached is not loosened to past due
    while Stripe still retries.
    """
    current = tenant.billing_state
    if status in _ENDED:
        return "canceled"
    if status in {"unpaid", "paused"}:
        return "restricted"
    if status in {"past_due", "incomplete"}:
        return "restricted" if current == "restricted" else "past_due"
    if status == "trialing":
        return "trialing"
    if has_failed_usage_invoice(session, tenant.id):
        return "restricted" if current == "restricted" else "past_due"
    return "active"


@dataclass(frozen=True)
class SubscriptionView:
    """The parts of a Stripe subscription Lodge mirrors."""

    id: str
    customer: str | None
    status: str
    item_id: str
    price_id: str | None
    trial_end: datetime | None
    current_period_end: datetime | None
    cancel_at_period_end: bool
    ended_at: datetime | None

    @classmethod
    def read(cls, subscription: dict[str, Any]) -> SubscriptionView:
        items = (subscription.get("items") or {}).get("data") or []
        if len(items) != 1:
            raise BillingError(f"Subscription {subscription.get('id')} must have one price")
        item = items[0]
        return cls(
            id=subscription["id"],
            customer=subscription.get("customer"),
            status=str(subscription.get("status")),
            item_id=item["id"],
            price_id=(item.get("price") or {}).get("id"),
            trial_end=stripe_time(subscription.get("trial_end")),
            # Stripe moved the billing period onto the subscription item.
            current_period_end=stripe_time(
                item.get("current_period_end") or subscription.get("current_period_end")
            ),
            cancel_at_period_end=bool(subscription.get("cancel_at_period_end")),
            ended_at=stripe_time(subscription.get("ended_at")),
        )


def apply_subscription(
    session: Session, tenant: Tenant, subscription: dict[str, Any], *, now: datetime | None = None
) -> str:
    """Mirror a subscription Stripe just returned onto its tenant; returns the outcome.

    The first subscription of an organization on a cardless Growth trial ends
    the trial: the paid plan starts at once with the default spend cap (the
    trial was never billed, so it had none) and the trial is recorded as
    upgraded. That holds whichever Stripe event arrives first.
    """
    from backend.modules.billing.growth_trial import end_trial_on_upgrade

    view = SubscriptionView.read(subscription)
    if tenant.stripe_customer_id not in (None, view.customer):
        raise BillingError("The subscription belongs to a different Stripe customer")
    if tenant.stripe_subscription_id not in (None, view.id):
        # An older subscription the tenant has since replaced.
        return "superseded_subscription"
    priced = plan_for_price(view.price_id)
    if priced is None:
        raise BillingError(f"Subscription {view.id} bills price {view.price_id}, not a plan")
    plan, interval = priced
    state = _state_for(session, tenant, view.status)
    before = _SubscriptionFacts.of(tenant)
    was_trial = tenant.on_growth_trial
    tenant.stripe_customer_id = view.customer
    tenant.stripe_subscription_id = view.id
    tenant.billing_interval = interval
    tenant.trial_ends_at = view.trial_end
    tenant.current_period_end = view.current_period_end
    tenant.cancel_at_period_end = view.cancel_at_period_end
    if state == "canceled":
        ended = view.ended_at or now or datetime.now(timezone.utc)
        tenant.canceled_at = tenant.canceled_at or ended
    else:
        tenant.canceled_at = None
        apply_plan(session, tenant, plan)
        if was_trial:
            if tenant.spend_cap_usd is None:
                tenant.spend_cap_usd = DEFAULT_SPEND_CAP_USD
            end_trial_on_upgrade(session, tenant, now=now)
    session.add(tenant)
    set_billing_state(session, tenant, state, reason=f"subscription_{view.status}", now=now)
    session.flush()
    _report_subscription(session, tenant, before)
    return f"subscription_{view.status}"


@dataclass(frozen=True)
class _SubscriptionFacts:
    """What the tenant mirrored of its subscription before a sync, to report what changed."""

    subscription_id: str | None
    plan: str
    interval: str | None
    state: str
    cancel_at_period_end: bool

    @classmethod
    def of(cls, tenant: Tenant) -> _SubscriptionFacts:
        return cls(
            subscription_id=tenant.stripe_subscription_id,
            plan=tenant.plan,
            interval=tenant.billing_interval,
            state=tenant.billing_state,
            cancel_at_period_end=bool(tenant.cancel_at_period_end),
        )


def _report_subscription(session: Session, tenant: Tenant, before: _SubscriptionFacts) -> None:
    """Report the trial, plan and cancellation changes this sync made; sent on commit.

    Every sync path (webhooks, plan actions, reconciliation) passes through
    here, and each report compares against the mirrored state, so a replayed
    or repeated sync reports nothing.
    """
    plan, interval, state = tenant.plan, tenant.billing_interval or "", tenant.billing_state
    if state == "trialing" and before.state != "trialing":
        analytics_events.trial_started(
            tenant_id=tenant.id, plan=plan, billing_interval=interval, session=session
        )
    if before.state == "trialing" and state == "active":
        analytics_events.trial_converted(
            tenant_id=tenant.id, plan=plan, billing_interval=interval, session=session
        )
    same_subscription = before.subscription_id is not None
    if (
        same_subscription
        and state != "canceled"
        and (before.plan, before.interval) != (plan, tenant.billing_interval)
    ):
        analytics_events.plan_changed(
            tenant_id=tenant.id,
            plan=plan,
            billing_interval=interval,
            previous_plan=before.plan,
            previous_billing_interval=before.interval,
            session=session,
        )
        if state == before.state:
            # A state change already updated the group, with the new plan.
            analytics_events.update_tenant_billing_group(
                tenant_id=tenant.id, billing_state=state, plan=plan, session=session
            )
    if state == "canceled" and before.state != "canceled":
        analytics_events.plan_ended(tenant_id=tenant.id, plan=plan, session=session)
    elif tenant.cancel_at_period_end and not (same_subscription and before.cancel_at_period_end):
        analytics_events.plan_cancellation_scheduled(
            tenant_id=tenant.id, plan=plan, session=session
        )
    elif same_subscription and before.cancel_at_period_end and not tenant.cancel_at_period_end:
        analytics_events.plan_cancellation_withdrawn(
            tenant_id=tenant.id, plan=plan, session=session
        )


def sync_subscription(session: Session, tenant: Tenant) -> str:
    """Re-read the tenant's subscription from Stripe and mirror it."""
    if not tenant.stripe_subscription_id:
        return "no_subscription"
    subscription = as_dict(stripe_client().subscriptions.retrieve(tenant.stripe_subscription_id))
    return apply_subscription(session, tenant, subscription)


def subscription_tenant(
    session: Session, subscription: dict[str, Any]
) -> tuple[Tenant | None, str | None]:
    """The tenant a subscription event concerns, locked, or the outcome that skips the event.

    The tenant is found by subscription id, else by customer. An event about a
    subscription the tenant has since replaced is skipped as superseded.
    """
    tenant = session.exec(
        select(Tenant).where(Tenant.stripe_subscription_id == subscription["id"]).with_for_update()
    ).first() or tenant_for_customer(session, subscription.get("customer"))
    if tenant is None:
        return None, "unknown_customer"
    if tenant.stripe_subscription_id not in (None, subscription["id"]):
        return tenant, "superseded_subscription"
    return tenant, None


def handle_subscription_event(session: Session, subscription: dict[str, Any]) -> tuple[str, Any]:
    """``customer.subscription.updated`` / ``.deleted``: re-read it and mirror it."""
    tenant, skipped = subscription_tenant(session, subscription)
    if tenant is None or skipped is not None:
        return skipped or "unknown_customer", tenant.id if tenant else None
    current = as_dict(stripe_client().subscriptions.retrieve(subscription["id"]))
    return apply_subscription(session, tenant, current), tenant.id


def link_checkout_subscription(
    session: Session, tenant: Tenant, *, customer_id: str | None, subscription_id: str
) -> str:
    """Adopt the subscription a Checkout session created and make its card the default.

    Usage invoices are charged to the customer's invoice default, which
    Checkout leaves unset in subscription mode, so the subscription's card
    becomes it. An organization whose plan ended may subscribe again before
    its data is deleted; the new subscription replaces the ended one. A
    cardless Growth trial ends here: the paid plan starts at once and the
    trial is recorded as upgraded (``apply_subscription``).
    """

    if tenant.stripe_customer_id not in (None, customer_id):
        raise BillingError("The Checkout session belongs to a different Stripe customer")
    if tenant.stripe_subscription_id not in (None, subscription_id):
        if tenant.billing_state != "canceled":
            raise BillingError("The organization already has a plan subscription")
        # A plan that ended is replaced by the new one, within the retention period.
        tenant.stripe_subscription_id = None
    subscription = as_dict(
        stripe_client().subscriptions.retrieve(
            subscription_id, params={"expand": ["default_payment_method"]}
        )
    )
    tenant.stripe_customer_id = customer_id
    session.add(tenant)
    session.flush()
    method = subscription.get("default_payment_method")
    method_id = method.get("id") if isinstance(method, dict) else method
    if method_id:
        attach_default_card(session, tenant, method_id)
    return apply_subscription(session, tenant, subscription)


def _active_subscription(tenant: Tenant) -> dict[str, Any]:
    if not tenant.stripe_subscription_id:
        raise BillingError("This organization has no plan subscription")
    if tenant.billing_state == "canceled":
        raise BillingError("This organization's plan has ended")
    return as_dict(stripe_client().subscriptions.retrieve(tenant.stripe_subscription_id))


def change_plan(session: Session, tenant: Tenant, plan: str, interval: str) -> str:
    """Switch the subscription to ``plan`` billed every ``interval``; Stripe prorates the fee.

    The new plan's allowances apply from the switch.
    """
    if plan not in PLANS or interval not in INTERVALS:
        raise BillingError("Choose Starter or Growth, billed monthly or yearly")
    price = price_for(plan, interval)
    view = SubscriptionView.read(_active_subscription(tenant))
    if view.price_id == price:
        return "unchanged"
    updated = stripe_client().subscriptions.update(
        view.id,
        params={
            "items": [{"id": view.item_id, "price": price}],
            "proration_behavior": "create_prorations",
            "cancel_at_period_end": False,
        },
    )
    return apply_subscription(session, tenant, as_dict(updated))


def set_cancel_at_period_end(session: Session, tenant: Tenant, cancel: bool) -> str:
    """Cancel the plan at the end of its paid period, or withdraw that cancellation."""
    view = SubscriptionView.read(_active_subscription(tenant))
    if view.cancel_at_period_end == cancel:
        return "unchanged"
    updated = stripe_client().subscriptions.update(view.id, params={"cancel_at_period_end": cancel})
    return apply_subscription(session, tenant, as_dict(updated))


def subscription_tenants(session: Session) -> list[Any]:
    """Tenants whose subscription the daily reconciliation re-reads."""
    return list(
        session.exec(
            select(Tenant.id).where(
                Tenant.status == "active",
                col(Tenant.stripe_subscription_id).is_not(None),
                Tenant.billing_state != "canceled",
            )
        ).all()
    )
