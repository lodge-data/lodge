"""Plan subscriptions: Checkout linking, subscription events, dunning and usage invoices."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlmodel import select

from backend.models.communications.notifications import Notification
from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import StripeEvent, TenantInvoice
from backend.modules.billing.charging import charge_group
from backend.modules.billing.payments import apply_invoice
from backend.modules.billing.tasks import reconcile_subscriptions
from backend.modules.billing.webhook import process_event
from backend.modules.metering.presets import GROWTH_PRESET, STARTER_PRESET
from backend.modules.metering.write_gate import tenant_write_block
from backend.tests.support.billing_plans import (
    DAY,
    add_admin,
    free_tenant,
    make_tenant,
    resources_of,
    stripe_event,
    subscribed_tenant,
)
from backend.tests.support.fake_stripe import PRICES, install_fake_stripe

pytestmark = pytest.mark.integration


@pytest.fixture
def fake_stripe(monkeypatch):
    return install_fake_stripe(monkeypatch)


# Checkout and subscription events.


def test_an_upgrade_checkout_puts_the_paid_plan_in_force_and_keeps_free_ai(db_session, fake_stripe):
    free_ai = {
        "mode": "funded",
        "included_monthly_usd": 5.0,
        "included_models": [{"provider": "azure_openai", "model": "gpt-6.1-terra"}],
        "after_allowance": "customer_key",
        "agent_model": {"provider": "azure_openai", "model": "gpt-6.1-terra"},
    }
    tenant = free_tenant(db_session, fake_stripe, stripe_customer_id=fake_stripe.add_customer())
    tenant.settings_json = {**tenant.settings_json, "ai_funding": free_ai}
    db_session.add(tenant)
    method_id = fake_stripe.add_card(tenant.stripe_customer_id, fingerprint="fp_upgrade")
    subscription_id = fake_stripe.add_subscription(
        tenant.stripe_customer_id,
        PRICES[("starter", "month")],
        default_payment_method=method_id,
    )

    outcome = process_event(
        db_session,
        stripe_event(
            "checkout.session.completed",
            {
                "id": "cs_upgrade",
                "mode": "subscription",
                "customer": tenant.stripe_customer_id,
                "subscription": subscription_id,
                "client_reference_id": str(tenant.id),
            },
        ),
    )

    db_session.refresh(tenant)
    assert outcome == "subscription_linked"
    assert tenant.stripe_subscription_id == subscription_id
    assert (tenant.plan, tenant.billing_interval, tenant.billing_state) == (
        "starter",
        "month",
        "active",
    )
    resources = resources_of(tenant)
    assert resources.free is False and all(a.billed for a in resources.allowances)
    compute = next(a for a in resources.allowances if a.metric == "compute_ms")
    assert compute.limit == STARTER_PRESET.resources.allowances[0].limit
    assert (tenant.settings_json["max_users"], tenant.settings_json["max_projects"]) == (5, 3)
    assert tenant.settings_json["ai_funding"]["included_monthly_usd"] == 5.0
    assert tenant.spend_cap_usd == Decimal("100")
    assert tenant.card_fingerprint == "fp_upgrade"
    invoice_settings = fake_stripe.customers_by_id[tenant.stripe_customer_id]["invoice_settings"]
    assert invoice_settings["default_payment_method"] == method_id


def test_a_legacy_trial_subscription_gets_the_paid_allowances(db_session, fake_stripe):
    tenant = make_tenant(db_session, fake_stripe)
    trial_end = int(time.time()) + 5 * DAY
    subscription_id = fake_stripe.add_subscription(
        tenant.stripe_customer_id,
        PRICES[("growth", "month")],
        status="trialing",
        trial_end=trial_end,
    )
    tenant.stripe_subscription_id = subscription_id
    db_session.add(tenant)

    process_event(
        db_session,
        stripe_event("customer.subscription.updated", {"id": subscription_id}),
    )

    db_session.refresh(tenant)
    assert (tenant.plan, tenant.billing_state) == ("growth", "trialing")
    assert tenant.trial_ends_at == datetime.fromtimestamp(trial_end, tz=timezone.utc)
    assert all(a.billed for a in resources_of(tenant).allowances)


def test_a_canceled_organization_can_subscribe_again_before_deletion(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe, status="canceled")
    tenant.billing_state = "canceled"
    tenant.canceled_at = datetime.now(timezone.utc) - timedelta(days=3)
    db_session.add(tenant)
    renewed = fake_stripe.add_subscription(tenant.stripe_customer_id, PRICES[("growth", "month")])

    outcome = process_event(
        db_session,
        stripe_event(
            "checkout.session.completed",
            {
                "id": "cs_return",
                "mode": "subscription",
                "customer": tenant.stripe_customer_id,
                "subscription": renewed,
                "client_reference_id": str(tenant.id),
            },
        ),
    )

    db_session.refresh(tenant)
    assert outcome == "subscription_linked"
    assert tenant.stripe_subscription_id == renewed
    assert (tenant.plan, tenant.billing_state, tenant.canceled_at) == ("growth", "active", None)


def test_a_live_organization_cannot_be_linked_to_a_second_subscription(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    first = tenant.stripe_subscription_id
    other = fake_stripe.add_subscription(tenant.stripe_customer_id, PRICES[("growth", "month")])

    outcome = process_event(
        db_session,
        stripe_event(
            "checkout.session.completed",
            {
                "id": "cs_second",
                "mode": "subscription",
                "customer": tenant.stripe_customer_id,
                "subscription": other,
                "client_reference_id": str(tenant.id),
            },
        ),
    )

    db_session.refresh(tenant)
    assert outcome == "rejected"
    assert tenant.stripe_subscription_id == first and tenant.plan == "starter"


def test_checkout_subscription_without_an_organization_is_not_applied(db_session, fake_stripe):
    outcome = process_event(
        db_session,
        stripe_event(
            "checkout.session.completed",
            {"id": "cs_signup", "mode": "subscription", "subscription": "sub_new"},
        ),
    )

    assert outcome == "unknown_tenant"


def test_trial_ending_applies_the_plans_soft_allowances_without_alarming_admins(
    db_session, fake_stripe
):
    tenant = subscribed_tenant(db_session, fake_stripe, status="trialing")
    admin = add_admin(db_session, tenant)
    fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = "active"

    outcome = process_event(
        db_session,
        stripe_event("customer.subscription.updated", {"id": tenant.stripe_subscription_id}),
    )

    db_session.refresh(tenant)
    assert outcome == "subscription_active"
    assert tenant.billing_state == "active"
    resources = resources_of(tenant)
    assert not resources.free and all(a.billed for a in resources.allowances)
    assert db_session.exec(select(Notification).where(Notification.user_id == admin.id)).all() == []


def test_subscription_events_read_stripe_not_the_payload(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    subscription = fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]
    subscription["items"]["data"][0]["price"] = {"id": PRICES[("growth", "year")]}

    # An older, out-of-order delivery still names the Starter price.
    process_event(
        db_session,
        stripe_event(
            "customer.subscription.updated",
            {
                "id": tenant.stripe_subscription_id,
                "status": "past_due",
                "items": {"data": [{"price": {"id": PRICES[("starter", "month")]}}]},
            },
        ),
    )

    db_session.refresh(tenant)
    assert (tenant.plan, tenant.billing_interval) == ("growth", "year")
    assert tenant.billing_state == "active"
    assert tenant.settings_json["max_users"] == GROWTH_PRESET.max_users
    assert tenant.settings_json["max_projects"] is None


@pytest.mark.parametrize(
    ("status", "state"),
    [("past_due", "past_due"), ("unpaid", "restricted"), ("paused", "restricted")],
)
def test_unpaid_fees_follow_dunning(db_session, fake_stripe, status, state):
    tenant = subscribed_tenant(db_session, fake_stripe)
    fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = status

    process_event(
        db_session,
        stripe_event("customer.subscription.updated", {"id": tenant.stripe_subscription_id}),
    )

    db_session.refresh(tenant)
    assert tenant.billing_state == state


def test_a_deleted_subscription_makes_the_organization_read_only_and_tells_admins(
    db_session, fake_stripe
):
    tenant = subscribed_tenant(db_session, fake_stripe)
    admin = add_admin(db_session, tenant)
    ended = int(time.time())
    subscription = fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]
    subscription.update({"status": "canceled", "ended_at": ended})

    outcome = process_event(
        db_session,
        stripe_event("customer.subscription.deleted", {"id": tenant.stripe_subscription_id}),
    )

    db_session.refresh(tenant)
    assert outcome == "subscription_canceled"
    assert tenant.billing_state == "canceled"
    assert tenant.canceled_at == datetime.fromtimestamp(ended, tz=timezone.utc)
    assert tenant_write_block(tenant) == "subscription_canceled"
    notices = db_session.exec(select(Notification).where(Notification.user_id == admin.id)).all()
    assert {n.payload["state"] for n in notices} == {"canceled"}


def test_an_event_for_a_replaced_subscription_is_ignored(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    old = fake_stripe.add_subscription(
        tenant.stripe_customer_id, PRICES[("growth", "month")], status="canceled"
    )

    outcome = process_event(
        db_session,
        stripe_event(
            "customer.subscription.deleted", {"id": old, "customer": tenant.stripe_customer_id}
        ),
    )

    db_session.refresh(tenant)
    assert outcome == "superseded_subscription"
    assert tenant.billing_state == "active" and tenant.plan == "starter"


def test_a_subscription_on_an_unknown_price_is_rejected_without_changes(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    subscription = fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]
    subscription["items"]["data"][0]["price"] = {"id": "price_not_a_plan"}
    event = stripe_event("customer.subscription.updated", {"id": tenant.stripe_subscription_id})

    outcome = process_event(db_session, event)

    db_session.refresh(tenant)
    assert outcome == "rejected"
    assert tenant.plan == "starter" and tenant.billing_interval == "month"
    stored = db_session.exec(select(StripeEvent).where(StripeEvent.id == event["id"])).one()
    assert stored.outcome == "rejected"


def test_trial_will_end_notifies_the_organizations_admins(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe, status="trialing")
    admin = add_admin(db_session, tenant)
    trial_end = int(datetime(2026, 11, 22, tzinfo=timezone.utc).timestamp())
    subscription = dict(fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id])
    subscription["trial_end"] = trial_end

    outcome = process_event(
        db_session, stripe_event("customer.subscription.trial_will_end", subscription)
    )

    assert outcome == "admins_notified"
    notices = db_session.exec(select(Notification).where(Notification.user_id == admin.id)).all()
    assert {n.verb for n in notices} == {"tenant.billing.trial_ending"}
    assert notices[0].payload["trial_ends_on"] == "2026-11-22"
    assert notices[0].payload["plan_name"] == "Starter"


# Usage invoices and the subscription together.


def _failed_usage_invoice(db_session, tenant: Tenant, stripe_invoice_id: str) -> TenantInvoice:
    month = datetime(2026, 9, 1, tzinfo=timezone.utc)
    invoice = TenantInvoice(
        tenant_id=tenant.id,
        period_start=month,
        period_end=datetime(2026, 10, 1, tzinfo=timezone.utc),
        status="finalized",
        lines=[],
        unsettled=[],
        total_microusd=9_000_000,
        stripe_invoice_id=stripe_invoice_id,
        payment_status="failed",
    )
    db_session.add(invoice)
    db_session.flush()
    return invoice


def test_a_paid_usage_invoice_restores_only_what_the_subscription_allows(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    tenant.billing_state = "past_due"
    db_session.add(tenant)
    _failed_usage_invoice(db_session, tenant, "in_usage")
    fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = "past_due"

    apply_invoice(db_session, {"id": "in_usage", "status": "paid"}, "paid")
    assert tenant.billing_state == "past_due"  # the plan fee is still unpaid

    fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = "active"
    reconcile_subscriptions(db_session)
    db_session.refresh(tenant)
    assert tenant.billing_state == "active"


def test_a_failed_usage_invoice_keeps_a_paid_up_plan_past_due(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    _failed_usage_invoice(db_session, tenant, "in_usage_failed")

    reconcile_subscriptions(db_session)

    db_session.refresh(tenant)
    assert tenant.billing_state == "past_due"


def test_a_canceled_organization_stays_canceled_whatever_its_last_invoice_does(
    db_session, fake_stripe
):
    tenant = subscribed_tenant(db_session, fake_stripe, status="canceled")
    tenant.billing_state = "canceled"
    tenant.canceled_at = datetime.now(timezone.utc)
    db_session.add(tenant)
    _failed_usage_invoice(db_session, tenant, "in_final")

    apply_invoice(db_session, {"id": "in_final", "status": "uncollectible"}, "uncollectible")

    assert tenant.billing_state == "canceled"


def test_the_last_month_of_an_ended_plan_charges_what_would_be_carried(db_session, fake_stripe):
    canceled_at = datetime(2026, 9, 12, tzinfo=timezone.utc)
    tenant = subscribed_tenant(db_session, fake_stripe, status="canceled")
    tenant.billing_state = "canceled"
    tenant.canceled_at = canceled_at
    db_session.add(tenant)
    small = TenantInvoice(
        tenant_id=tenant.id,
        period_start=datetime(2026, 9, 1, tzinfo=timezone.utc),
        period_end=datetime(2026, 10, 1, tzinfo=timezone.utc),
        status="finalized",
        lines=[],
        unsettled=[],
        total_microusd=1_200_000,
        payment_status="none",
    )
    db_session.add(small)
    db_session.flush()

    assert charge_group(db_session, small) == [small]


def test_a_handler_failing_after_a_state_change_leaves_nothing_committed(
    db_session, fake_stripe, monkeypatch
):
    from backend.modules.billing import state

    tenant = subscribed_tenant(db_session, fake_stripe)
    db_session.commit()
    fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = "unpaid"

    def boom(*_args, **_kwargs):
        raise RuntimeError("notification store unavailable")

    # The state change and its audit row are written before the notification.
    monkeypatch.setattr(state, "notify_admins", boom)
    event = stripe_event("customer.subscription.updated", {"id": tenant.stripe_subscription_id})

    with pytest.raises(RuntimeError):
        process_event(db_session, event)
    db_session.rollback()

    assert db_session.get(StripeEvent, event["id"]) is None
    db_session.refresh(tenant)
    assert tenant.billing_state == "active"
