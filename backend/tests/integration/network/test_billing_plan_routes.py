"""Plan subscriptions: the plan routes, Free upgrades, Free limits and deletion after retention."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
import stripe

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.billing import retention
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.tenants import organization_purge
from backend.tests.support.billing_plans import (
    HOUR_MS,
    free_tenant,
    make_tenant,
    resources_of,
    route_client,
    subscribed_tenant,
)
from backend.tests.support.fake_stripe import PRICES, install_fake_stripe

pytestmark = pytest.mark.integration


@pytest.fixture
def fake_stripe(monkeypatch):
    return install_fake_stripe(monkeypatch)


def test_switching_plan_and_interval_prorates_and_applies_the_new_allowances(
    db_session, fake_stripe
):
    tenant = subscribed_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)

    response = client.put("/api/billing/self/plan", json={"plan": "growth", "interval": "year"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["plan"], body["billing_interval"], body["fee_usd"]) == ("growth", "year", 1_490)
    assert body["plan_changes_enabled"] is True
    assert [o["plan"] for o in body["plan_options"]] == ["starter", "growth"]
    update = fake_stripe.subscription_updates[-1]
    assert update["proration_behavior"] == "create_prorations"
    assert update["items"][0]["price"] == PRICES[("growth", "year")]
    db_session.refresh(tenant)
    compute = next(a for a in resources_of(tenant).allowances if a.metric == "compute_ms")
    assert compute.limit == 100 * HOUR_MS


def test_switching_to_the_current_plan_changes_nothing(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)

    response = route_client(db_session, tenant).put(
        "/api/billing/self/plan", json={"plan": "starter", "interval": "month"}
    )

    assert response.status_code == 200
    assert fake_stripe.subscription_updates == []


def test_a_stripe_failure_answers_with_a_reason_and_changes_nothing(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)
    body = {"plan": "growth", "interval": "month"}

    fake_stripe.update_error = stripe.CardError(
        "Your card was declined.", None, "card_declined", http_status=402
    )
    declined = client.put("/api/billing/self/plan", json=body)
    fake_stripe.update_error = stripe.APIConnectionError("Stripe is unreachable")
    unreachable = client.put("/api/billing/self/plan", json=body)

    assert (declined.status_code, declined.json()["detail"]) == (409, "Your card was declined.")
    assert unreachable.status_code == 502
    assert "Try again" in unreachable.json()["detail"]
    db_session.refresh(tenant)
    assert (tenant.plan, tenant.billing_state) == ("starter", "active")


def test_the_trial_start_route_is_gone(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)

    response = route_client(db_session, tenant).post("/api/billing/self/plan/start")

    assert response.status_code in (404, 405)


def test_plan_changes_are_refused_for_ended_plans_enterprise_and_unconfigured_prices(
    db_session, fake_stripe, monkeypatch
):
    from backend.config import settings

    canceled = subscribed_tenant(db_session, fake_stripe)
    canceled.billing_state = "canceled"
    db_session.add(canceled)
    enterprise = make_tenant(db_session, fake_stripe)
    body = {"plan": "growth", "interval": "month"}

    assert (
        route_client(db_session, canceled).put("/api/billing/self/plan", json=body).status_code
        == 409
    )
    summary = route_client(db_session, enterprise).get("/api/billing/self").json()
    assert summary["plan"] == "enterprise" and summary["plan_changes_enabled"] is False
    assert (
        route_client(db_session, enterprise).put("/api/billing/self/plan", json=body).status_code
        == 409
    )
    assert (
        route_client(db_session, canceled)
        .put("/api/billing/self/plan", json={"plan": "enterprise", "interval": "month"})
        .status_code
        == 422
    )
    live = subscribed_tenant(db_session, fake_stripe)
    monkeypatch.setattr(settings, "stripe_price_growth_month", "")
    assert (
        route_client(db_session, live).put("/api/billing/self/plan", json=body).status_code == 503
    )


def test_a_free_organization_reports_plan_free_with_empty_trial_fields(db_session, fake_stripe):
    tenant = free_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)

    summary = client.get("/api/billing/self")
    status_body = client.get("/api/billing/self/status").json()

    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert (body["plan"], body["billing_state"], body["fee_usd"]) == ("free", "active", None)
    assert "trial_days_left" not in body
    assert (body["trial_ends_at"], body["days_left"]) == (None, None)
    assert (status_body["plan"], status_body["trial_ends_at"], status_body["days_left"]) == (
        "free",
        None,
        None,
    )
    assert [o["plan"] for o in body["plan_options"]] == ["starter", "growth"]
    # Free has no subscription yet, and upgrading opens Checkout for one.
    assert body["plan_changes_enabled"] is True
    assert body["limits"]["users"]["limit"] == 3
    assert body["limits"]["projects"]["limit"] == 2
    assert body["limits"]["concurrent_jobs"]["limit"] == 1
    included = {line["metric"]: line["included_units"] for line in body["usage"]}
    assert included["compute_ms"] == 5
    assert status_body == {
        "plan": "free",
        "billing_state": "active",
        "write_block": None,
        "grace_ends_at": None,
        "trial_ends_at": None,
        "days_left": None,
        "upgrade_offered": True,
    }


def test_cancelling_ends_the_plan_at_the_period_end_and_resume_undoes_it(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)

    cancelled = client.post("/api/billing/self/plan/cancel")

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["cancel_at_period_end"] is True
    assert cancelled.json()["billing_state"] == "active"
    assert fake_stripe.subscription_updates[-1] == {"cancel_at_period_end": True}
    db_session.refresh(tenant)
    assert tenant.cancel_at_period_end is True

    resumed = client.post("/api/billing/self/plan/resume")

    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["cancel_at_period_end"] is False
    assert fake_stripe.subscription_updates[-1] == {"cancel_at_period_end": False}


def test_cancelling_twice_calls_stripe_once(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    client = route_client(db_session, tenant)

    client.post("/api/billing/self/plan/cancel")
    again = client.post("/api/billing/self/plan/cancel")

    assert again.status_code == 200
    assert len(fake_stripe.subscription_updates) == 1


def test_cancel_is_refused_for_an_ended_plan_and_reports_stripe_failures(db_session, fake_stripe):
    ended = subscribed_tenant(db_session, fake_stripe)
    ended.billing_state = "canceled"
    db_session.add(ended)
    live = subscribed_tenant(db_session, fake_stripe)
    fake_stripe.update_error = stripe.APIConnectionError("Stripe is unreachable")

    refused = route_client(db_session, ended).post("/api/billing/self/plan/cancel")
    unreachable = route_client(db_session, live).post("/api/billing/self/plan/cancel")

    assert refused.status_code == 409
    assert unreachable.status_code == 502
    db_session.refresh(live)
    assert live.cancel_at_period_end is False


def test_the_summary_names_the_card_on_file(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)
    method = fake_stripe.add_card(tenant.stripe_customer_id)
    fake_stripe.customers_by_id[tenant.stripe_customer_id]["invoice_settings"][
        "default_payment_method"
    ] = method
    tenant.card_fingerprint = "fp_test"
    db_session.add(tenant)
    db_session.flush()

    body = route_client(db_session, tenant).get("/api/billing/self").json()

    assert body["card"] == {"brand": "visa", "last4": "4242", "exp_month": 12, "exp_year": 2030}


def test_the_summary_still_loads_when_stripe_cannot_read_the_card(
    db_session, fake_stripe, monkeypatch
):
    from backend.tests.support.fake_stripe import FakeStripe

    tenant = subscribed_tenant(db_session, fake_stripe, card_fingerprint="fp_test")

    def unreachable(*_args, **_kwargs):
        raise stripe.APIConnectionError("Stripe is unreachable")

    monkeypatch.setattr(FakeStripe._Customers, "retrieve", unreachable)

    response = route_client(db_session, tenant).get("/api/billing/self")

    assert response.status_code == 200, response.text
    assert response.json()["card"] is None
    assert response.json()["has_card"] is True


def _growth_trial(db_session, fake_stripe) -> Tenant:
    tenant = subscribed_tenant(db_session, fake_stripe, plan="growth", status="trialing")
    tenant.trial_ends_at = datetime.now(timezone.utc) + timedelta(days=14)
    db_session.add(tenant)
    db_session.flush()
    return tenant


def test_a_builders_code_makes_the_next_plan_charge_free_until_it_ends(db_session, fake_stripe):
    tenant = _growth_trial(db_session, fake_stripe)
    ends = tenant.trial_ends_at + timedelta(days=120)
    fake_stripe.add_discount(tenant.stripe_subscription_id, end=int(ends.timestamp()))

    body = route_client(db_session, tenant).get("/api/billing/self").json()

    assert body["fee_usd"] == 149
    assert body["next_charge_usd"] == 0
    assert body["discount"]["name"] == "Lodge Builders"
    assert body["discount"]["percent_off"] == 100
    assert datetime.fromisoformat(body["discount"]["ends_at"]) == ends.replace(microsecond=0)


def test_a_discount_that_ends_before_the_next_charge_does_not_lower_it(db_session, fake_stripe):
    tenant = _growth_trial(db_session, fake_stripe)
    ends = tenant.trial_ends_at - timedelta(days=1)
    fake_stripe.add_discount(tenant.stripe_subscription_id, end=int(ends.timestamp()))

    body = route_client(db_session, tenant).get("/api/billing/self").json()

    assert body["discount"]["name"] == "Lodge Builders"
    assert body["next_charge_usd"] == 149


def test_an_amount_off_discount_lowers_the_charge_by_that_amount(db_session, fake_stripe):
    tenant = _growth_trial(db_session, fake_stripe)
    fake_stripe.add_discount(
        tenant.stripe_subscription_id, name="Launch", percent_off=None, amount_off_cents=5000
    )

    body = route_client(db_session, tenant).get("/api/billing/self").json()

    assert body["discount"]["amount_off_usd"] == 50
    assert body["discount"]["ends_at"] is None
    assert body["next_charge_usd"] == 99


def test_a_coupon_for_another_product_does_not_apply_to_the_plan(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe, plan="starter")
    item = fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["items"]["data"][0]
    item["price"]["product"] = "prod_starter"
    fake_stripe.add_discount(tenant.stripe_subscription_id, products=["prod_growth"])

    body = route_client(db_session, tenant).get("/api/billing/self").json()

    assert body["discount"] is None
    assert body["next_charge_usd"] == 29


def test_the_summary_still_loads_when_stripe_cannot_read_the_discount(
    db_session, fake_stripe, monkeypatch
):
    from backend.tests.support.fake_stripe import FakeStripe

    tenant = _growth_trial(db_session, fake_stripe)
    fake_stripe.add_discount(tenant.stripe_subscription_id)

    def unreachable(*_args, **_kwargs):
        raise stripe.APIConnectionError("Stripe is unreachable")

    monkeypatch.setattr(FakeStripe._Subscriptions, "retrieve", unreachable)

    response = route_client(db_session, tenant).get("/api/billing/self")

    assert response.status_code == 200, response.text
    assert response.json()["discount"] is None
    assert response.json()["next_charge_usd"] == 149


def test_plan_options_carry_each_plans_limits_allowances_and_features(db_session, fake_stripe):
    tenant = subscribed_tenant(db_session, fake_stripe)

    options = route_client(db_session, tenant).get("/api/billing/self").json()["plan_options"]

    starter, growth = options
    assert starter == {
        "plan": "starter",
        "name": "Starter",
        "monthly_usd": 29,
        "yearly_usd": 290,
        "max_users": 5,
        "max_projects": 3,
        "max_concurrent_jobs": 2,
        "compute_hours": 20,
        "files_gib": 10,
        "database_gib": 2,
        "features": [],
    }
    assert growth["max_projects"] is None
    assert (growth["max_users"], growth["max_concurrent_jobs"]) == (25, 5)
    assert (growth["compute_hours"], growth["files_gib"], growth["database_gib"]) == (100, 50, 10)
    assert growth["features"] == ["sso", "scim", "audit_log", "audit_streaming"]


# Free's hard allowances.


def test_a_free_allowance_refuses_with_free_limit_reached(db_session, fake_stripe):
    from backend.modules.metering.resources import admit_resources

    tenant = free_tenant(db_session, fake_stripe)

    def admit(quantity: int):
        return admit_resources(
            db_session,
            tenant_id=tenant.id,
            project_id=None,
            quantities={"compute_ms": quantity},
            operation_id=uuid.uuid4(),
            kind="inference",
        )

    admit(5 * HOUR_MS)  # the whole monthly compute allowance
    with pytest.raises(AdmissionRefused) as refused:
        admit(1)

    assert (refused.value.reason, refused.value.metric) == ("free_limit_reached", "compute_ms")


# Deletion after the retention period.


class _Storage:
    def __init__(self, keys: list[str]):
        self.keys = keys

    def list(self, prefix: str = ""):
        return iter(list(self.keys))

    def delete(self, key: str) -> None:
        self.keys.remove(key)


def _expired(db_session, fake, *, days_ago: int = 31, closed: bool = True) -> Tenant:
    tenant = subscribed_tenant(db_session, fake, status="canceled")
    tenant.billing_state = "canceled"
    tenant.canceled_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    db_session.add(tenant)
    if closed:
        start = tenant.canceled_at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        db_session.add(
            TenantInvoice(
                tenant_id=tenant.id,
                period_start=start,
                period_end=start + timedelta(days=31),
                status="finalized",
                lines=[],
                unsettled=[],
                total_microusd=0,
                payment_status="none",
            )
        )
    db_session.flush()
    return tenant


def test_an_organization_is_deleted_30_days_after_its_plan_ended(
    db_session, fake_stripe, monkeypatch
):
    storage = _Storage(["documents/a.pdf", "tables/b.parquet"])
    monkeypatch.setattr(organization_purge, "get_object_storage", lambda: storage)
    tenant = _expired(db_session, fake_stripe)
    tenant_id = tenant.id

    assert tenant_id in retention.retention_due(db_session)
    assert retention.delete_expired(db_session, tenant_id) is True

    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id) is None
    assert storage.keys == []


@pytest.mark.parametrize("case", ["recent", "unclosed", "resubscribed", "enterprise"])
def test_retention_keeps_organizations_that_must_not_be_deleted_yet(
    db_session, fake_stripe, monkeypatch, case
):
    storage = _Storage(["documents/a.pdf"])
    monkeypatch.setattr(organization_purge, "get_object_storage", lambda: storage)
    tenant = _expired(
        db_session, fake_stripe, days_ago=5 if case == "recent" else 31, closed=case != "unclosed"
    )
    if case == "resubscribed":
        fake_stripe.subscriptions_by_id[tenant.stripe_subscription_id]["status"] = "active"
    if case == "enterprise":
        tenant.plan = "enterprise"
        db_session.add(tenant)
        db_session.flush()

    assert retention.delete_expired(db_session, tenant.id) is False

    db_session.refresh(tenant)
    assert tenant.status == "active"
    assert storage.keys == ["documents/a.pdf"]
