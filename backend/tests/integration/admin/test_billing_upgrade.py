"""Upgrading from Free: the Checkout the route opens and the plan the webhook puts in force."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
import stripe
from fastapi.testclient import TestClient
from sqlmodel import select

from backend.models.audit.logs import AuditLog
from backend.modules.billing.webhook import process_event
from backend.tests.support.billing_plans import (
    free_tenant,
    make_tenant,
    resources_of,
    route_client,
    stripe_event,
    subscribed_tenant,
)
from backend.tests.support.fake_stripe import PRICES
from backend.tests.support.fake_stripe_checkout import install_fake_stripe_checkout

pytestmark = pytest.mark.integration

FRONTEND = "https://lodge.example.com"


@pytest.fixture
def fake_stripe(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "frontend_url", FRONTEND)
    return install_fake_stripe_checkout(monkeypatch)


def _upgrade(client: TestClient, plan: str = "growth", interval: str = "year"):
    return client.post("/api/billing/self/upgrade", json={"plan": plan, "interval": interval})


def test_upgrade_opens_a_no_trial_subscription_checkout_for_the_organization(
    db_session, fake_stripe
):
    tenant = free_tenant(db_session, fake_stripe)

    response = _upgrade(route_client(db_session, tenant))

    assert response.status_code == 200, response.text
    url = response.json()["url"]
    [created] = fake_stripe.checkout_sessions_by_id.values()
    assert url == created["url"]
    assert created["mode"] == "subscription"
    assert created["line_items"] == [{"price": PRICES[("growth", "year")], "quantity": 1}]
    assert created["client_reference_id"] == str(tenant.id)
    assert created["metadata"] == {"lodge_tenant_id": str(tenant.id)}
    assert created["subscription_data"] == {"metadata": {"lodge_tenant_id": str(tenant.id)}}
    assert "trial_period_days" not in json.dumps(created)
    assert created["success_url"] == f"{FRONTEND}/admin/billing-usage?upgrade=done"
    assert created["cancel_url"] == f"{FRONTEND}/admin/billing-usage"
    assert created["payment_method_collection"] == "always"
    db_session.refresh(tenant)
    assert tenant.stripe_customer_id == created["customer"]
    assert tenant.plan == "free"
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "tenant.billing.upgrade_started",
            AuditLog.target_id == str(tenant.id),
        )
    ).first()
    assert audit is not None


def test_billing_offers_the_plans_to_a_free_organization_but_not_a_marketplace_one(
    db_session, fake_stripe
):
    free = free_tenant(db_session, fake_stripe)
    billed_elsewhere = free_tenant(db_session, fake_stripe, marketplace="microsoft")

    offered = route_client(db_session, free).get("/api/billing/self").json()
    not_offered = route_client(db_session, billed_elsewhere).get("/api/billing/self").json()

    assert offered["plan_changes_enabled"] is True
    assert not_offered["plan_changes_enabled"] is False
    # The in-app plan picker follows the same rule: the status every member
    # polls offers it to Free, never to a marketplace-billed organization.
    assert offered["upgrade_offered"] is True
    assert not_offered["upgrade_offered"] is False
    assert (
        route_client(db_session, billed_elsewhere)
        .get("/api/billing/self/status")
        .json()["upgrade_offered"]
        is False
    )


def test_completing_the_upgrade_checkout_starts_the_paid_plan_at_once(db_session, fake_stripe):
    tenant = free_tenant(db_session, fake_stripe)
    _upgrade(route_client(db_session, tenant), plan="starter", interval="month")
    [checkout_id] = fake_stripe.checkout_sessions_by_id

    completed = fake_stripe.complete_checkout(checkout_id, fingerprint="fp_upgrade")
    outcome = process_event(db_session, stripe_event("checkout.session.completed", completed))

    db_session.refresh(tenant)
    assert outcome == "subscription_linked"
    assert (tenant.plan, tenant.billing_interval, tenant.billing_state) == (
        "starter",
        "month",
        "active",
    )
    assert tenant.trial_ends_at is None
    resources = resources_of(tenant)
    assert resources.free is False and all(a.billed for a in resources.allowances)
    assert tenant.settings_json["max_users"] == 5
    assert tenant.spend_cap_usd == Decimal("100")
    assert tenant.card_fingerprint == "fp_upgrade"
    summary = route_client(db_session, tenant).get("/api/billing/self").json()
    assert summary["plan"] == "starter" and summary["plan_changes_enabled"] is True
    # A paid plan changes on Billing & Usage, not in the in-app picker.
    assert summary["upgrade_offered"] is False


def test_a_second_upgrade_expires_the_first_checkout(db_session, fake_stripe):
    tenant = free_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)

    _upgrade(client)
    _upgrade(client, plan="starter", interval="month")

    first, second = fake_stripe.checkout_sessions_by_id.values()
    assert (first["status"], second["status"]) == ("expired", "open")
    assert first["customer"] == second["customer"]


def test_no_second_checkout_while_a_paid_plan_awaits_its_webhook(db_session, fake_stripe):
    """A Checkout completed in one tab, before Stripe's webhook links it, must
    not let another tab start a second paid plan the organization pays for."""
    tenant = free_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)
    _upgrade(client, plan="starter", interval="month")
    [first] = fake_stripe.checkout_sessions_by_id
    fake_stripe.complete_checkout(first, fingerprint="fp_first_tab")

    response = _upgrade(client)

    assert response.status_code == 409, response.text
    assert "still being confirmed" in response.json()["detail"]
    assert list(fake_stripe.checkout_sessions_by_id) == [first]


@pytest.mark.parametrize("kind", ["subscribed", "enterprise", "marketplace"])
def test_upgrade_is_refused_where_it_does_not_apply(db_session, fake_stripe, kind):
    if kind == "subscribed":
        tenant = subscribed_tenant(db_session, fake_stripe)
    elif kind == "enterprise":
        tenant = make_tenant(db_session, fake_stripe)
    else:
        tenant = free_tenant(db_session, fake_stripe, marketplace="microsoft")

    response = _upgrade(route_client(db_session, tenant))

    assert response.status_code == 409, response.text
    assert fake_stripe.checkout_sessions_by_id == {}


def test_an_ended_plan_may_upgrade_again(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe, status="canceled")
    tenant.billing_state = "canceled"
    db_session.add(tenant)

    response = _upgrade(route_client(db_session, tenant))

    assert response.status_code == 200, response.text


def test_upgrade_validates_the_plan_and_reports_stripe_failures(
    db_session, fake_stripe, monkeypatch
):
    from backend.config import settings

    tenant = free_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)

    assert _upgrade(client, plan="enterprise").status_code == 422
    assert _upgrade(client, plan="free").status_code == 422
    assert _upgrade(client, interval="week").status_code == 422

    from backend.modules.billing import plan_checkout

    def unreachable(*_args, **_kwargs):
        raise stripe.APIConnectionError("Stripe is unreachable")

    with monkeypatch.context() as patched:
        patched.setattr(plan_checkout, "expire_open_checkouts", unreachable)
        assert _upgrade(client).status_code == 502

    monkeypatch.setattr(settings, "stripe_price_growth_year", "")
    assert _upgrade(client).status_code == 503


def test_upgrade_needs_the_frontend_url(db_session, fake_stripe, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "frontend_url", "")
    tenant = free_tenant(db_session, fake_stripe)

    assert _upgrade(route_client(db_session, tenant)).status_code == 503


def test_signup_checkout_returns_to_the_page_it_names_either_way(db_session, fake_stripe):
    from backend.modules.billing.plan_checkout import start_plan_checkout

    tenant = free_tenant(db_session, fake_stripe)

    url = start_plan_checkout(
        db_session, tenant, "starter", "year", return_path="/projects/abc/chat/def"
    )

    [created] = fake_stripe.checkout_sessions_by_id.values()
    assert url == created["url"]
    assert created["line_items"] == [{"price": PRICES[("starter", "year")], "quantity": 1}]
    assert created["success_url"] == f"{FRONTEND}/projects/abc/chat/def"
    assert created["cancel_url"] == f"{FRONTEND}/projects/abc/chat/def"
    assert created["client_reference_id"] == str(tenant.id)
    assert "trial_period_days" not in json.dumps(created)


def test_signup_checkout_refuses_a_return_page_outside_lodge(db_session, fake_stripe):
    from backend.modules.billing.plan_checkout import start_plan_checkout
    from backend.modules.billing.stripe_api import BillingError

    tenant = free_tenant(db_session, fake_stripe)

    with pytest.raises(BillingError, match="inside Lodge"):
        start_plan_checkout(
            db_session, tenant, "growth", "month", return_path="https://evil.example.com/"
        )

    assert fake_stripe.checkout_sessions_by_id == {}
