"""Microsoft Marketplace fulfillment: configuring the organization, webhook operations,
daily reconciliation and deletion after the retention period."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import select

from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import MarketplaceOperation, MarketplaceSubscription
from backend.modules.billing import retention
from backend.modules.billing.marketplace import daily
from backend.modules.billing.marketplace.client import Party
from backend.modules.billing.marketplace.operations import apply_operation
from backend.modules.billing.marketplace.subscriptions import (
    MarketplaceRefused,
    configure_organization,
)
from backend.modules.billing.plan_limits import limit_message
from backend.modules.tenants import organization_purge
from backend.tests.support.billing_plans import resources_of, route_client
from backend.tests.support.fake_microsoft_marketplace import BUYER_TENANT, install_fake_marketplace

pytestmark = pytest.mark.integration


@pytest.fixture
def fake(monkeypatch):
    return install_fake_marketplace(monkeypatch)


def _identity(object_id: str = "buyer-1", email: str | None = "dana@plant.example"):
    return MicrosoftIdentity(
        tenant_id=BUYER_TENANT,
        object_id=object_id,
        display_name="Dana Ruiz",
        email=email,
        verified_email=email,
    )


def _configured(db_session, fake, **subscription):
    purchase, _token = fake.add_subscription(**subscription)
    configured = configure_organization(db_session, purchase, _identity())
    db_session.flush()
    assert configured.created is True
    tenant = db_session.get(Tenant, configured.row.tenant_id)
    return purchase, configured.user, configured.row, tenant


def test_a_purchase_creates_the_organization_held_to_the_plan_it_bought(db_session, fake):
    purchase, user, row, tenant = _configured(db_session, fake, plan_id="growth")

    assert (tenant.plan, tenant.marketplace, tenant.billing_state) == (
        "growth",
        "microsoft",
        "active",
    )
    assert tenant.display_name == "Badger Steel"
    assert tenant.stripe_customer_id is None and tenant.spend_cap_usd is None
    resources = resources_of(tenant)
    assert resources.free is False
    assert resources.allowances and all(
        a.overage_usd_per_unit is None for a in resources.allowances
    )
    assert tenant.settings_json["max_users"] == 25
    assert (user.email, user.auth_provider, user.external_id) == (
        "dana@plant.example",
        "microsoft",
        f"{BUYER_TENANT}:buyer-1",
    )
    assert user.is_admin and user.tenant_id == tenant.id and user.hashed_password is None
    projects = db_session.exec(select(Project).where(Project.tenant_id == tenant.id)).all()
    assert [p.name for p in projects] == ["First project"]
    assert (row.external_id, row.plan_id, row.status, row.activated_at) == (
        purchase.id,
        "growth",
        "pending",
        None,
    )


def test_the_same_buyer_returning_signs_in_to_the_same_organization(db_session, fake):
    purchase, user, row, tenant = _configured(db_session, fake)

    again = configure_organization(db_session, purchase, _identity())

    assert again.created is False
    assert (again.user.id, again.row.id) == (user.id, row.id)
    assert db_session.exec(select(Tenant).where(Tenant.display_name == "Badger Steel")).all() == [
        tenant
    ]


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("stranger", "not_purchaser"),
        ("unsubscribed", "unsubscribed"),
        ("unknown_plan", "unknown_plan"),
        ("taken_email", "account_exists"),
        ("unverified_email", "email_unverified"),
    ],
)
def test_a_purchase_that_cannot_configure_an_organization_is_refused(db_session, fake, case, code):
    plan = "platinum" if case == "unknown_plan" else "starter"
    status = "Unsubscribed" if case == "unsubscribed" else "PendingFulfillmentStart"
    # The subscription still names an email, but Microsoft vouches for none.
    purchase, _token = fake.add_subscription(plan_id=plan, status=status)
    if case == "taken_email":
        db_session.add(User(email="Dana@Plant.example", display_name="Dana", auth_provider="local"))
        db_session.flush()
    email = None if case == "unverified_email" else "dana@plant.example"
    identity = _identity("someone-else") if case == "stranger" else _identity(email=email)

    with pytest.raises(MarketplaceRefused) as refused:
        configure_organization(db_session, purchase, identity)

    assert refused.value.code == code


def test_someone_else_cannot_enter_an_organization_already_configured(db_session, fake):
    purchase, _user, _row, _tenant = _configured(db_session, fake)
    other = _identity("buyer-2")
    fake.set(
        purchase.id,
        beneficiary=Party(tenant_id=BUYER_TENANT, object_id="buyer-2", email="sam@plant.example"),
    )

    with pytest.raises(MarketplaceRefused) as refused:
        configure_organization(db_session, fake.subscriptions[purchase.id], other)

    assert refused.value.code == "already_configured"


def test_a_plan_change_applies_the_new_plan_once_and_answers_success(db_session, fake):
    purchase, _user, row, tenant = _configured(db_session, fake)
    operation = fake.add_operation(purchase.id, "ChangePlan", plan_id="growth")

    applied = apply_operation(db_session, operation)
    replayed = apply_operation(db_session, operation)

    assert (applied.outcome, applied.answer) == ("plan_changed", True)
    assert (replayed.outcome, replayed.answer) == ("duplicate", True)
    db_session.refresh(tenant)
    assert tenant.plan == "growth" and tenant.settings_json["max_users"] == 25
    assert all(a.overage_usd_per_unit is None for a in resources_of(tenant).allowances)
    record = db_session.get(MarketplaceOperation, operation.id)
    assert (record.outcome, record.tenant_id) == ("plan_changed", tenant.id)


@pytest.mark.parametrize(
    ("action", "plan", "outcome"),
    [
        ("ChangePlan", "platinum", "unknown_plan"),
        ("ChangeQuantity", None, "quantity_not_supported"),
    ],
)
def test_an_operation_lodge_cannot_apply_answers_failure(db_session, fake, action, plan, outcome):
    purchase, _user, _row, tenant = _configured(db_session, fake)

    applied = apply_operation(db_session, fake.add_operation(purchase.id, action, plan_id=plan))

    assert (applied.outcome, applied.answer) == (outcome, False)
    db_session.refresh(tenant)
    assert tenant.plan == "starter"


def test_suspend_reinstate_and_unsubscribe_move_the_organization(db_session, fake):
    purchase, _user, row, tenant = _configured(db_session, fake)

    suspended = apply_operation(db_session, fake.add_operation(purchase.id, "Suspend"))
    db_session.refresh(tenant)
    assert (suspended.answer, tenant.billing_state, row.status) == (None, "restricted", "suspended")

    reinstated = apply_operation(db_session, fake.add_operation(purchase.id, "Reinstate"))
    db_session.refresh(tenant)
    assert (reinstated.answer, tenant.billing_state, row.status) == (True, "active", "subscribed")

    ended = apply_operation(db_session, fake.add_operation(purchase.id, "Unsubscribe"))
    db_session.refresh(tenant)
    assert (ended.answer, tenant.billing_state, row.status) == (None, "canceled", "unsubscribed")
    assert tenant.canceled_at is not None


def test_an_operation_for_an_unknown_subscription_is_recorded_and_refused(db_session, fake):
    operation = fake.add_operation("not-a-lodge-subscription", "Reinstate")

    applied = apply_operation(db_session, operation)

    assert (applied.outcome, applied.answer) == ("unknown_subscription", False)


def test_reconciliation_activates_a_pending_purchase_and_mirrors_changes(db_session, fake):
    purchase, _user, row, tenant = _configured(db_session, fake)

    assert row.id in daily.reconcilable(db_session)
    daily.reconcile(db_session, row.id)
    assert fake.activated == [purchase.id]
    assert row.status == "subscribed" and row.activated_at is not None

    fake.set(purchase.id, status="Suspended", plan_id="growth")
    daily.reconcile(db_session, row.id)
    db_session.refresh(tenant)
    assert (row.status, row.plan_id) == ("suspended", "growth")
    assert (tenant.billing_state, tenant.plan) == ("restricted", "growth")


class _Storage:
    def __init__(self, keys: list[str]):
        self.keys = keys

    def list(self, prefix: str = ""):
        return iter(list(self.keys))

    def delete(self, key: str) -> None:
        self.keys.remove(key)


def _ended(db_session, fake, *, days_ago: int):
    purchase, _user, row, tenant = _configured(db_session, fake)
    fake.set(purchase.id, status="Unsubscribed")
    row.status = "unsubscribed"
    tenant.billing_state = "canceled"
    tenant.canceled_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    db_session.add_all([row, tenant])
    db_session.flush()
    return purchase, tenant


def test_an_ended_microsoft_organization_is_deleted_after_retention(db_session, fake, monkeypatch):
    storage = _Storage(["documents/a.pdf"])
    monkeypatch.setattr(organization_purge, "get_object_storage", lambda: storage)
    _purchase, tenant = _ended(db_session, fake, days_ago=31)
    tenant_id = tenant.id

    assert tenant_id in retention.retention_due(db_session)
    assert retention.delete_expired(db_session, tenant_id) is True

    db_session.expire_all()
    assert db_session.get(Tenant, tenant_id) is None
    assert storage.keys == []


@pytest.mark.parametrize("case", ["recent", "reinstated", "gone_from_microsoft"])
def test_retention_asks_microsoft_before_deleting(db_session, fake, monkeypatch, case):
    storage = _Storage(["documents/a.pdf"])
    monkeypatch.setattr(organization_purge, "get_object_storage", lambda: storage)
    purchase, tenant = _ended(db_session, fake, days_ago=5 if case == "recent" else 31)
    if case == "reinstated":
        fake.set(purchase.id, status="Subscribed")
    if case == "gone_from_microsoft":
        del fake.subscriptions[purchase.id]

    deleted = retention.delete_expired(db_session, tenant.id)

    if case == "gone_from_microsoft":
        # Microsoft no longer knowing the subscription means it ended.
        assert deleted is True
        return
    assert deleted is False
    db_session.refresh(tenant)
    assert tenant.status == "active"
    assert storage.keys == ["documents/a.pdf"]
    if case == "reinstated":
        assert tenant.billing_state == "active" and tenant.canceled_at is None


def test_lodge_plan_card_and_spend_cap_actions_refuse_a_microsoft_plan(db_session, fake):
    _purchase, _user, _row, tenant = _configured(db_session, fake)
    client = route_client(db_session, tenant)

    for method, path, body in [
        ("put", "/api/billing/self/plan", {"plan": "growth", "interval": "month"}),
        ("post", "/api/billing/self/plan/cancel", None),
        ("post", "/api/billing/self/portal", None),
        ("put", "/api/billing/self/spend-cap", {"spend_cap_usd": "10"}),
    ]:
        response = (
            getattr(client, method)(path, json=body) if body else getattr(client, method)(path)
        )
        assert response.status_code == 409, (path, response.text)
        assert "Azure portal" in response.json()["detail"]

    summary = client.get("/api/billing/self")
    assert summary.status_code == 200, summary.text
    assert summary.json()["marketplace"] == "microsoft"


def test_a_limit_message_points_a_microsoft_organization_to_azure(db_session, fake):
    _purchase, _user, _row, tenant = _configured(db_session, fake)

    message = limit_message(tenant, "max_users", limit=5, current=5)

    assert "change the plan to Growth in the Azure portal" in message
    assert "Billing & Usage" not in message


def test_a_subscription_row_is_unique_per_microsoft_subscription(db_session, fake):
    purchase, _user, row, _tenant = _configured(db_session, fake)

    rows = db_session.exec(
        select(MarketplaceSubscription).where(MarketplaceSubscription.external_id == purchase.id)
    ).all()

    assert rows == [row]
