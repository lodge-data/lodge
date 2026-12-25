"""Billing reports to analytics once per real change, after it commits, and never blocks it.

Covers every billing call site: month close and its charge, invoice webhooks,
dunning, the spend cap, and the plan subscription (trial, plan change,
cancellation) whichever path syncs it.
"""

from __future__ import annotations

import time
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from backend.modules.analytics.properties import ALLOWED_PROPERTIES
from backend.modules.billing.webhook import process_event
from backend.tests.integration.admin.test_billing_month_close import (
    AUGUST,
    SEPTEMBER,
    _close,
    _compute_hours,
    _invoices,
    _self_serve_tenant,
)
from backend.tests.support.analytics import RecordedAnalytics
from backend.tests.support.billing_plans import (
    DAY,
    make_tenant,
    route_client,
    stripe_event,
    subscribed_tenant,
)
from backend.tests.support.fake_stripe import PRICES, install_fake_stripe

pytestmark = pytest.mark.integration


@pytest.fixture
def fake_stripe(monkeypatch):
    return install_fake_stripe(monkeypatch)


def _properties(message: dict[str, Any]) -> dict[str, Any]:
    """The event's own properties, checked against the allowlist.

    PostHog system properties (``$...``) and the ``environment`` every event
    carries are left out so each test states only what its event adds.
    """
    properties = message["properties"]
    assert {k for k in properties if not k.startswith("$")} <= set(ALLOWED_PROPERTIES)
    return {k: v for k, v in properties.items() if not k.startswith("$") and k != "environment"}


def _group_sets(recorded: RecordedAnalytics, tenant_id) -> list[dict[str, Any]]:
    return [
        message["properties"]["$group_set"]
        for message in recorded.named("$groupidentify")
        if message["properties"]["$group_key"] == str(tenant_id)
    ]


def _billing_states(recorded: RecordedAnalytics, tenant_id) -> list[str]:
    return [group["billing_state"] for group in _group_sets(recorded, tenant_id)]


def _declined_month(db_session, fake_stripe):
    tenant = _self_serve_tenant(db_session, fake_stripe, "analytics-dunning")
    _compute_hours(db_session, tenant, 50, AUGUST)
    fake_stripe.decline = "card_declined"
    _close(db_session, SEPTEMBER + timedelta(days=1))
    db_session.commit()
    db_session.refresh(tenant)
    [invoice] = _invoices(db_session, tenant)
    return tenant, invoice


def _sync(db_session, tenant, event_type: str = "customer.subscription.updated") -> str:
    outcome = process_event(
        db_session, stripe_event(event_type, {"id": tenant.stripe_subscription_id})
    )
    db_session.commit()
    return outcome


# Usage invoices and dunning.


def test_month_close_reports_the_finalized_invoice_with_its_amount(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    tenant = _self_serve_tenant(db_session, fake_stripe, "analytics-finalized")
    _compute_hours(db_session, tenant, 50, AUGUST)

    _close(db_session, SEPTEMBER + timedelta(days=1))
    db_session.commit()

    [invoice] = _invoices(db_session, tenant)
    [finalized] = recorded_analytics.named("invoice_finalized")
    assert _properties(finalized) == {
        "tenant_id": str(tenant.id),
        "invoice_id": str(invoice.id),
        "amount_microusd": 9_000_000,
    }


def test_declined_charge_reports_payment_failed_once_with_the_stripe_code(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    from backend.modules.billing.tasks import reconcile_open_invoices

    tenant, invoice = _declined_month(db_session, fake_stripe)
    # Reconciliation sees the same failure again: no second report.
    reconcile_open_invoices(db_session)
    db_session.commit()

    [failed] = recorded_analytics.named("payment_failed")
    assert _properties(failed) == {
        "tenant_id": str(tenant.id),
        "invoice_id": str(invoice.id),
        "error_code": "card_declined",
    }
    assert _billing_states(recorded_analytics, tenant.id) == ["past_due"]
    assert recorded_analytics.named("billing_restricted") == []
    assert recorded_analytics.named("invoice_paid") == []


def test_restriction_and_restore_each_report_once_with_the_reason(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    from backend.modules.billing.payments import apply_invoice
    from backend.modules.billing.state import restrict_overdue

    tenant, invoice = _declined_month(db_session, fake_stripe)
    overdue = tenant.billing_state_changed_at + timedelta(days=7)

    restrict_overdue(db_session, now=overdue)
    restrict_overdue(db_session, now=overdue)
    db_session.commit()
    stripe_invoice = fake_stripe.invoices_by_id[invoice.stripe_invoice_id]
    stripe_invoice.update(status="paid", status_transitions={"paid_at": 1_790_000_000})
    apply_invoice(db_session, stripe_invoice, "paid")
    db_session.commit()

    [restricted] = recorded_analytics.named("billing_restricted")
    assert _properties(restricted) == {"tenant_id": str(tenant.id), "reason": "grace_period_ended"}
    [restored] = recorded_analytics.named("billing_restored")
    assert _properties(restored) == {"tenant_id": str(tenant.id)}
    [paid] = recorded_analytics.named("invoice_paid")
    assert _properties(paid)["amount_microusd"] == 9_000_000
    assert _billing_states(recorded_analytics, tenant.id) == ["past_due", "restricted", "active"]
    assert {group["plan"] for group in _group_sets(recorded_analytics, tenant.id)} == {"starter"}


def test_spend_cap_reports_once_per_crossing(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    from backend.modules.billing.state import refresh_tenant_month_to_date

    tenant = _self_serve_tenant(db_session, fake_stripe, "analytics-cap")
    tenant.spend_cap_usd = Decimal("1.00")
    db_session.add(tenant)
    _compute_hours(db_session, tenant, 50, AUGUST)
    now = AUGUST + timedelta(days=10)

    refresh_tenant_month_to_date(db_session, tenant, now=now)
    refresh_tenant_month_to_date(db_session, tenant, now=now + timedelta(hours=1))
    db_session.commit()

    [capped] = recorded_analytics.named("spend_cap_reached")
    assert _properties(capped) == {"tenant_id": str(tenant.id)}


def test_lowering_the_cap_below_spend_reports_it_and_raising_it_does_not(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics, monkeypatch
):
    from types import SimpleNamespace

    from backend.modules.billing import state

    tenant = subscribed_tenant(db_session, fake_stripe, spend_cap_usd=Decimal("100"))
    db_session.commit()
    client = route_client(db_session, tenant)
    # This month so far rates at $5.00.
    monkeypatch.setattr(
        state, "rate_month", lambda *_args, **_kwargs: SimpleNamespace(total_microusd=5_000_000)
    )

    lowered = client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": "1.00"})
    still_under = client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": "2.00"})
    raised = client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": "50.00"})

    assert [r.status_code for r in (lowered, still_under, raised)] == [200, 200, 200]
    [capped] = recorded_analytics.named("spend_cap_reached")
    assert _properties(capped) == {"tenant_id": str(tenant.id)}


def test_webhook_failure_then_payment_reports_each_once_across_replays(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    tenant, invoice = _declined_month(db_session, fake_stripe)
    stripe_invoice = fake_stripe.invoices_by_id[invoice.stripe_invoice_id]
    paid = {**stripe_invoice, "status": "paid", "status_transitions": {"paid_at": 1_790_000_000}}
    failed_event = stripe_event("invoice.payment_failed", stripe_invoice)
    paid_event = stripe_event("invoice.paid", paid)

    for event in (failed_event, failed_event, paid_event, paid_event):
        process_event(db_session, event)
        db_session.commit()

    assert len(recorded_analytics.named("payment_failed")) == 1
    [paid_report] = recorded_analytics.named("invoice_paid")
    assert _properties(paid_report)["invoice_id"] == str(invoice.id)
    assert len(recorded_analytics.named("billing_restored")) == 1


# Commit discipline.


def test_a_rolled_back_billing_change_reports_nothing(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    from backend.modules.billing.state import set_billing_state

    tenant = _self_serve_tenant(db_session, fake_stripe, "analytics-rollback")

    set_billing_state(db_session, tenant, "restricted", reason="invoice_uncollectible")
    db_session.rollback()
    db_session.commit()

    assert recorded_analytics.named("billing_restricted") == []
    assert recorded_analytics.named("$groupidentify") == []


def test_a_rejected_webhook_event_reports_nothing_of_its_rolled_back_work(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics, monkeypatch
):
    """The handler runs in a SAVEPOINT; a rejected event rolls it back, the webhook commits."""
    from backend.modules.billing import webhook
    from backend.modules.billing.state import set_billing_state
    from backend.modules.billing.stripe_api import BillingError

    tenant = subscribed_tenant(db_session, fake_stripe)
    db_session.commit()

    def restrict_then_refuse(session, _subscription):
        set_billing_state(session, tenant, "restricted", reason="invoice_uncollectible")
        raise BillingError("contradicts what Lodge holds")

    monkeypatch.setitem(webhook.HANDLERS, "customer.subscription.updated", restrict_then_refuse)

    assert _sync(db_session, tenant) == "rejected"

    assert recorded_analytics.named("billing_restricted") == []
    assert _group_sets(recorded_analytics, tenant.id) == []


def test_an_applied_webhook_event_reports_only_once_the_webhook_commits(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    tenant = subscribed_tenant(db_session, fake_stripe)
    db_session.commit()
    fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = "unpaid"

    process_event(
        db_session,
        stripe_event("customer.subscription.updated", {"id": tenant.stripe_subscription_id}),
    )
    # The handler's SAVEPOINT was released, but nothing is durable yet.
    assert recorded_analytics.named("billing_restricted") == []
    db_session.commit()

    [restricted] = recorded_analytics.named("billing_restricted")
    assert _properties(restricted)["reason"] == "subscription_unpaid"


def test_an_analytics_failure_does_not_block_the_billing_write(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics, monkeypatch
):
    from backend.modules.analytics import client
    from backend.modules.billing.state import set_billing_state

    def broken(*_args, **_kwargs):
        raise RuntimeError("analytics queue unavailable")

    monkeypatch.setattr(client, "after_commit", broken)
    tenant = _self_serve_tenant(db_session, fake_stripe, "analytics-broken")

    changed = set_billing_state(db_session, tenant, "restricted", reason="invoice_uncollectible")
    db_session.commit()

    db_session.refresh(tenant)
    assert changed and tenant.billing_state == "restricted"
    assert recorded_analytics.named("billing_restricted") == []


# Plan subscription: trial, plan changes and cancellation.


def test_checkout_trial_reports_trial_started_once(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    tenant = make_tenant(db_session, fake_stripe)
    trial_end = int(time.time()) + 14 * DAY
    subscription_id = fake_stripe.add_subscription(
        tenant.stripe_customer_id,
        PRICES[("growth", "year")],
        status="trialing",
        trial_end=trial_end,
        period_end=trial_end,
    )
    checkout = stripe_event(
        "checkout.session.completed",
        {
            "id": "cs_analytics_trial",
            "mode": "subscription",
            "customer": tenant.stripe_customer_id,
            "subscription": subscription_id,
            "client_reference_id": str(tenant.id),
        },
    )

    process_event(db_session, checkout)
    db_session.commit()
    _sync(db_session, tenant)

    [started] = recorded_analytics.named("trial_started")
    assert _properties(started) == {
        "tenant_id": str(tenant.id),
        "plan": "growth",
        "billing_interval": "year",
    }
    assert recorded_analytics.named("plan_changed") == []
    assert _group_sets(recorded_analytics, tenant.id)[-1] == {
        "billing_state": "trialing",
        "plan": "growth",
    }


def test_a_legacy_trial_turning_paid_reports_the_trial_converted(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    tenant = subscribed_tenant(db_session, fake_stripe, status="trialing")
    db_session.commit()
    fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = "active"

    assert _sync(db_session, tenant) == "subscription_active"
    [converted] = recorded_analytics.named("trial_converted")
    assert _properties(converted) == {
        "tenant_id": str(tenant.id),
        "plan": "starter",
        "billing_interval": "month",
    }
    assert recorded_analytics.named("trial_started") == []
    assert recorded_analytics.named("billing_restored") == []


def test_switching_plan_reports_the_change_and_updates_the_group(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    tenant = subscribed_tenant(db_session, fake_stripe)
    db_session.commit()
    client = route_client(db_session, tenant)

    switched = client.put("/api/billing/self/plan", json={"plan": "growth", "interval": "year"})
    unchanged = client.put("/api/billing/self/plan", json={"plan": "growth", "interval": "year"})
    _sync(db_session, tenant)

    assert (switched.status_code, unchanged.status_code) == (200, 200)
    [changed] = recorded_analytics.named("plan_changed")
    assert _properties(changed) == {
        "tenant_id": str(tenant.id),
        "plan": "growth",
        "billing_interval": "year",
        "previous_plan": "starter",
        "previous_billing_interval": "month",
    }
    assert _group_sets(recorded_analytics, tenant.id) == [
        {"billing_state": "active", "plan": "growth"}
    ]


def test_cancelling_then_withdrawing_then_ending_reports_each_once(
    db_session, fake_stripe, recorded_analytics: RecordedAnalytics
):
    tenant = subscribed_tenant(db_session, fake_stripe)
    db_session.commit()
    subscription = fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]

    subscription["cancel_at_period_end"] = True
    _sync(db_session, tenant)
    _sync(db_session, tenant)
    subscription["cancel_at_period_end"] = False
    _sync(db_session, tenant)
    subscription["cancel_at_period_end"] = True
    _sync(db_session, tenant)
    subscription.update(status="canceled", ended_at=int(time.time()))
    _sync(db_session, tenant, "customer.subscription.deleted")
    _sync(db_session, tenant, "customer.subscription.deleted")

    expected = {"tenant_id": str(tenant.id), "plan": "starter"}
    scheduled = recorded_analytics.named("plan_cancellation_scheduled")
    assert [_properties(event) for event in scheduled] == [expected, expected]
    [withdrawn] = recorded_analytics.named("plan_cancellation_withdrawn")
    assert _properties(withdrawn) == expected
    [ended] = recorded_analytics.named("plan_ended")
    assert _properties(ended) == expected
    assert _billing_states(recorded_analytics, tenant.id) == ["canceled"]
