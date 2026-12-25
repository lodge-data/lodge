"""The plan chosen on the pricing page, carried through email signup.

Free (or no choice, or a choice Lodge does not know) lands in a Free
workspace. Starter lands on Starter's Stripe Checkout, signed in, and falls
back to the Free workspace when Checkout cannot open. Growth starts the
cardless 14-day trial, and falls back to Free when the trial is refused.
Every step goes through the real routes and the test database; Stripe is the
in-memory fake and outgoing email is captured.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.tenants.growth_trials import GrowthTrial
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION
from backend.modules.tenants.self_serve_plan_entry import (
    CHECKOUT_FAILED_VERB,
    PlanChoice,
    plan_choice,
)
from backend.modules.tenants.self_serve_welcome import deliver_welcome_emails
from backend.tests.support.fake_stripe import PRICES
from backend.tests.support.fake_stripe_checkout import install_fake_stripe_checkout
from backend.tests.support.self_serve_signup import (
    ACCEPTING_ADMIN_ID,
    IDEA,
    configure_self_serve_signup,
    register_accepting_admin,
    seed_free_ai_models,
    signup_tenants,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

EMAIL = "alex@northstar.example"
PASSWORD = "correct horse battery"
FRONTEND = "https://app.lodge.example"
GROWTH_TRIAL_LINE = "Your 14-day Growth trial is on. No card needed."
FREE_AFTER_TRIAL_LINE = (
    "This email already had a Growth trial, so your organization is on the Free plan. "
    "You can choose a plan any time in Billing."
)


@pytest.fixture
def mailbox(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, session_factory
) -> dict[str, list]:
    configure_self_serve_signup(monkeypatch)
    seed_free_ai_models(db_session, monkeypatch)
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)
    sent: dict[str, list] = {"verification": [], "welcome": []}
    monkeypatch.setattr(
        "backend.api.self_serve.send_self_serve_verification_email",
        lambda _session, **kwargs: sent["verification"].append(kwargs),
    )
    monkeypatch.setattr(
        "backend.modules.communications.onboarding_email.send_resend_email",
        lambda **kwargs: sent["welcome"].append(kwargs),
    )
    return sent


def _sign_up(client: TestClient, mailbox: dict, **fields: object):
    body = {
        "email": EMAIL,
        "display_name": "Alex Morgan",
        "terms_version": CURRENT_TERMS_VERSION,
        **fields,
    }
    response = client.post("/api/self-serve/signup", json=body)
    assert response.status_code == 202, response.text
    token = mailbox["verification"][-1]["token"]
    return client.post(
        "/api/self-serve/verify",
        params={"token": token},
        data={"password": PASSWORD},
        follow_redirects=False,
    )


def _signed_in(response) -> bool:
    return any(c.startswith("access_token=") for c in response.headers.get_list("set-cookie"))


def _organization(db_session: Session) -> tuple[Tenant, SelfServeSignup]:
    db_session.expire_all()
    user = db_session.exec(select(User).where(User.email == EMAIL)).one()
    row = db_session.exec(select(SelfServeSignup).where(SelfServeSignup.email == EMAIL)).one()
    return db_session.get(Tenant, user.tenant_id), row


@pytest.mark.parametrize(
    ("plan", "interval", "expected"),
    [
        (None, None, PlanChoice(plan="growth", interval="month")),
        ("free", "year", PlanChoice(plan="free", interval=None)),
        (" FREE ", None, PlanChoice(plan="free", interval=None)),
        ("enterprise", "month", PlanChoice(plan="growth", interval="month")),
        ("", "", PlanChoice(plan="growth", interval="month")),
        (7, None, PlanChoice(plan="growth", interval="month")),
        (" Growth ", None, PlanChoice(plan="growth", interval="month")),
        ("growth", "year", PlanChoice(plan="growth", interval="year")),
        ("starter", "YEAR", PlanChoice(plan="starter", interval="year")),
        ("starter", "fortnight", PlanChoice(plan="starter", interval="month")),
    ],
)
def test_no_plan_means_the_growth_trial_and_only_free_asks_for_free(plan, interval, expected) -> None:
    assert plan_choice(plan, interval) == expected


def test_the_pricing_pages_free_button_lands_in_a_free_workspace(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    response = _sign_up(client, mailbox, intended_workflow=IDEA, plan="free")

    assert response.status_code == 303, response.text
    assert urlparse(response.headers["location"]).path.endswith("/research")
    tenant, row = _organization(db_session)
    assert (tenant.plan, tenant.billing_state) == ("free", "active")
    assert (row.plan, row.billing_interval) == ("free", None)
    assert row.terms_version == CURRENT_TERMS_VERSION
    assert row.terms_accepted_at is not None


@pytest.mark.parametrize(
    "fields",
    [{}, {"plan": "platinum", "interval": "decade"}, {"plan": ["growth"]}],
)
def test_no_plan_or_an_unknown_one_starts_the_growth_trial(
    client: TestClient, db_session: Session, mailbox: dict, fields: dict
) -> None:
    response = _sign_up(client, mailbox, intended_workflow=IDEA, **fields)

    assert response.status_code == 303, response.text
    assert urlparse(response.headers["location"]).path.endswith("/research")
    tenant, row = _organization(db_session)
    assert (tenant.plan, tenant.billing_state) == ("growth", "trialing")
    assert tenant.on_growth_trial and tenant.stripe_subscription_id is None
    assert (row.plan, row.billing_interval) == ("growth", "month")


def test_starter_signs_in_and_opens_starter_checkout_that_returns_to_the_first_page(
    client: TestClient, db_session: Session, mailbox: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    stripe = install_fake_stripe_checkout(monkeypatch)

    response = _sign_up(client, mailbox, intended_workflow=IDEA, plan="starter", interval="year")

    assert response.status_code == 303, response.text
    assert _signed_in(response)
    [checkout] = stripe.checkout_sessions_by_id.values()
    assert response.headers["location"] == checkout["url"]
    tenant, row = _organization(db_session)
    assert checkout["mode"] == "subscription"
    assert checkout["line_items"] == [{"price": PRICES[("starter", "year")], "quantity": 1}]
    assert checkout["client_reference_id"] == str(tenant.id)
    assert "trial" not in str(checkout)
    first_page = urlparse(checkout["success_url"])
    assert f"{first_page.scheme}://{first_page.netloc}" == FRONTEND
    assert first_page.path.endswith("/research")
    assert checkout["cancel_url"] == checkout["success_url"]
    # The plan starts only when Checkout completes; until then the workspace is Free.
    assert tenant.plan == "free"
    assert tenant.stripe_customer_id == checkout["customer"]
    assert (row.plan, row.billing_interval) == ("starter", "year")

    assert deliver_welcome_emails(db_session) == 1
    [welcome] = mailbox["welcome"]
    assert "trial" not in welcome["text"].lower()
    assert "starter" not in welcome["text"].lower()


def test_starter_lands_in_the_free_workspace_when_checkout_cannot_open(
    client: TestClient, db_session: Session, mailbox: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_accepting_admin(db_session)
    monkeypatch.setattr(settings, "stripe_secret_key", "")

    response = _sign_up(client, mailbox, plan="starter", interval="month")

    assert response.status_code == 303, response.text
    assert _signed_in(response)
    assert urlparse(response.headers["location"]).path.endswith("/setup")
    tenant, row = _organization(db_session)
    assert (tenant.plan, tenant.billing_state) == ("free", "active")
    assert row.status == "provisioned"
    alerts = db_session.exec(
        select(Notification).where(Notification.verb == CHECKOUT_FAILED_VERB)
    ).all()
    # Every system administrator hears about it; the organization's own admin does not.
    recipients = {alert.user_id for alert in alerts}
    assert ACCEPTING_ADMIN_ID in recipients
    for recipient in recipients:
        operator = db_session.get(User, recipient)
        assert operator.is_admin and operator.tenant_id is None
    assert {alert.delivery for alert in alerts} == {"in_app", "email"}
    assert all(alert.payload == {"signup_id": str(row.id), "plan": "starter"} for alert in alerts)


def test_growth_starts_the_cardless_trial_and_the_welcome_says_so(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    response = _sign_up(client, mailbox, plan="growth")

    assert response.status_code == 303, response.text
    assert _signed_in(response)
    assert urlparse(response.headers["location"]).path.endswith("/setup")
    tenant, row = _organization(db_session)
    assert (tenant.plan, tenant.billing_state) == ("growth", "trialing")
    assert tenant.on_growth_trial
    assert tenant.stripe_subscription_id is None
    trial = db_session.exec(select(GrowthTrial).where(GrowthTrial.tenant_id == tenant.id)).one()
    assert trial.email == EMAIL
    assert trial.ends_at - trial.started_at == timedelta(days=14)
    assert (row.plan, row.billing_interval) == ("growth", "month")

    assert deliver_welcome_emails(db_session) == 1
    [welcome] = mailbox["welcome"]
    assert GROWTH_TRIAL_LINE in welcome["text"]


def test_a_refused_growth_trial_leaves_a_working_free_workspace(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    # This email already had a Growth trial in an organization since deleted.
    now = datetime.now(timezone.utc)
    db_session.add(
        GrowthTrial(
            email=EMAIL,
            started_at=now - timedelta(days=40),
            ends_at=now - timedelta(days=26),
            ended_at=now - timedelta(days=26),
            outcome="organization_deleted",
        )
    )
    db_session.commit()

    response = _sign_up(client, mailbox, intended_workflow=IDEA, plan="growth", interval="year")

    assert response.status_code == 303, response.text
    assert _signed_in(response)
    assert urlparse(response.headers["location"]).path.endswith("/research")
    tenant, row = _organization(db_session)
    assert (tenant.plan, tenant.billing_state) == ("free", "active")
    assert not tenant.on_growth_trial
    assert (
        db_session.exec(select(GrowthTrial).where(GrowthTrial.tenant_id == tenant.id)).first()
        is None
    )
    assert row.status == "provisioned"

    # The signup page offered the trial before it could know; the welcome,
    # sent only to this inbox, says why the organization is on Free.
    assert deliver_welcome_emails(db_session) == 1
    [welcome] = mailbox["welcome"]
    assert GROWTH_TRIAL_LINE not in welcome["text"]
    assert FREE_AFTER_TRIAL_LINE in welcome["text"]


def test_a_failure_while_creating_the_organization_leaves_nothing_and_the_link_usable(
    client: TestClient, db_session: Session, mailbox: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"count": 0}
    from backend.modules.tenants import organization

    real_add_member = organization.add_member

    def _fail_once(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("forced failure while seeding the first project")
        return real_add_member(*args, **kwargs)

    monkeypatch.setattr(organization, "add_member", _fail_once)
    body = {"email": EMAIL, "display_name": "Alex Morgan", "terms_version": CURRENT_TERMS_VERSION}
    assert client.post("/api/self-serve/signup", json=body).status_code == 202
    token = mailbox["verification"][-1]["token"]

    with pytest.raises(RuntimeError, match="forced failure"):
        client.post(
            "/api/self-serve/verify",
            params={"token": token},
            data={"password": PASSWORD},
            follow_redirects=False,
        )

    db_session.expire_all()
    assert db_session.exec(signup_tenants()).all() == []
    assert db_session.exec(select(User).where(User.email == EMAIL)).first() is None
    row = db_session.exec(select(SelfServeSignup).where(SelfServeSignup.email == EMAIL)).one()
    assert (row.status, row.tenant_id, row.user_id) == ("pending", None, None)

    retried = client.post(
        "/api/self-serve/verify",
        params={"token": token},
        data={"password": PASSWORD},
        follow_redirects=False,
    )

    assert retried.status_code == 303, retried.text
    assert len(db_session.exec(signup_tenants()).all()) == 1
