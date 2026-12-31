"""Google and Microsoft sign-ins against the database: link, refuse, or create an organization."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from backend.api.auth import external_signin
from backend.api.auth import google as google_routes
from backend.api.auth import microsoft as microsoft_routes
from backend.api.auth.external_signin import SignInContext
from backend.config import settings
from backend.core.auth.google.accounts import GoogleAccountRefused
from backend.core.auth.google.signin import GoogleIdentity
from backend.core.auth.microsoft.accounts import MicrosoftAccountRefused
from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
from backend.core.middleware.principal_context import principal_scope
from backend.models.access.mfa import MfaCredential
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.communications.conversations import Conversation
from backend.models.communications.notifications import Notification
from backend.models.tenants.growth_trials import GrowthTrial
from backend.models.tenants.oidc_configs import TenantOidcConfig
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION
from backend.modules.tenants.self_serve_attribution import SignupAttribution
from backend.modules.tenants.self_serve_identity import SignupContext
from backend.modules.tenants.self_serve_plan_entry import CHECKOUT_FAILED_VERB, plan_choice
from backend.tests.support.database_fixtures import FIXTURE_READER
from backend.tests.support.fake_stripe_checkout import install_fake_stripe_checkout
from backend.tests.support.self_serve_signup import (
    IDEA,
    configure_self_serve_signup,
    register_accepting_admin,
    seed_free_ai_models,
    signup_tenants,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]

REQUEST = SimpleNamespace(client=SimpleNamespace(host="203.0.113.7"), headers={})


@pytest.fixture
def lodge(
    db_session: Session, session_factory, monkeypatch: pytest.MonkeyPatch, redis_client
) -> Iterator[Session]:
    configure_self_serve_signup(monkeypatch)
    seed_free_ai_models(db_session, monkeypatch)
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)
    monkeypatch.setattr(external_signin, "get_session", session_factory)
    # The callback runs before anyone is signed in: no caller for row-level security.
    with principal_scope(None):
        yield db_session


def _email() -> str:
    return f"dana-{uuid.uuid4().hex[:8]}@gmail.com"


def _google(
    email: str, subject: str | None = None, hosted_domain: str | None = None
) -> GoogleIdentity:
    return GoogleIdentity(
        subject=subject or uuid.uuid4().hex,
        email=email,
        display_name="Dana Ruiz",
        hosted_domain=hosted_domain,
    )


def _microsoft(email: str, *, verified: bool = True) -> MicrosoftIdentity:
    return MicrosoftIdentity(
        tenant_id="22222222-2222-2222-2222-222222222222",
        object_id=uuid.uuid4().hex,
        display_name="Dana Ruiz",
        email=email,
        verified_email=email if verified else None,
    )


def _existing_user(session: Session, email: str, **fields: object) -> User:
    tenant = Tenant(name=f"Plant {uuid.uuid4().hex[:6]}", slug=f"plant-{uuid.uuid4().hex[:8]}")
    session.add(tenant)
    session.flush()
    user = User(email=email, display_name="Before", is_active=True, tenant_id=tenant.id, **fields)
    session.add(user)
    session.commit()
    return user


def _verbs(session: Session, user_id: uuid.UUID) -> set[str]:
    return set(
        session.exec(select(AuditLog.event_type).where(AuditLog.actor_user_id == user_id)).all()
    )


def _signup_context() -> SignInContext:
    return SignInContext(
        next_path="/",
        intent="signup",
        signup=SignupContext(
            idea=IDEA,
            posthog_distinct_id="a0000106-0000-4000-9000-000000000106",
            attribution=SignupAttribution.model_validate(
                {"utm_source": "newsletter", "utm_campaign": "launch"}
            ),
        ),
    )


def test_google_links_an_existing_password_account(lodge: Session) -> None:
    email = _email()
    user = _existing_user(lodge, email)
    identity = _google(email.upper())

    signed_in = google_routes._sign_in(identity, SignInContext(next_path="/home"), REQUEST)

    assert signed_in.landing_path == "/home"
    assert signed_in.token.access_token
    lodge.expire_all()
    linked = lodge.get(User, user.id)
    assert (linked.auth_provider, linked.external_id) == ("google", identity.subject)
    assert {"auth.google.linked", "login.success"} <= _verbs(lodge, user.id)
    assert lodge.exec(signup_tenants().where(Tenant.plan == "free")).all() == []


def test_google_links_a_workspace_account_on_its_own_domain(lodge: Session) -> None:
    email = f"dana-{uuid.uuid4().hex[:8]}@plant.example"
    user = _existing_user(lodge, email)
    identity = _google(email, hosted_domain="plant.example")

    google_routes._sign_in(identity, SignInContext(next_path="/home"), REQUEST)

    lodge.expire_all()
    assert lodge.get(User, user.id).auth_provider == "google"


def test_google_never_links_a_work_address_it_does_not_control(lodge: Session) -> None:
    """A consumer Google account can outlive its owner's work mailbox: a former
    employee must not take over the address's new owner's Lodge account."""
    email = f"dana-{uuid.uuid4().hex[:8]}@plant.example"
    user = _existing_user(lodge, email)

    for identity in (_google(email), _google(email, hosted_domain="elsewhere.example")):
        with pytest.raises(GoogleAccountRefused) as refused:
            google_routes._sign_in(identity, SignInContext(next_path="/home"), REQUEST)
        assert refused.value.code == "email_not_owned"

    lodge.expire_all()
    unchanged = lodge.get(User, user.id)
    assert (unchanged.auth_provider, unchanged.external_id) == ("local", None)
    assert lodge.exec(signup_tenants().where(Tenant.plan == "free")).all() == []


def test_new_organizations_from_one_ip_share_the_signup_limit(
    lodge: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(external_signin.settings, "self_serve_signup_requests_per_hour_ip", 1)
    existing = _email()
    _existing_user(lodge, existing)
    before = len(lodge.exec(signup_tenants()).all())

    google_routes._sign_in(_google(_email()), SignInContext(intent="signup"), REQUEST)
    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(_email()), SignInContext(intent="signup"), REQUEST)
    # Existing accounts still sign in: only new organizations are counted.
    google_routes._sign_in(_google(existing), SignInContext(), REQUEST)

    assert refused.value.code == "signup_rate_limited"
    assert len(lodge.exec(signup_tenants()).all()) == before + 1


def test_google_signs_in_a_linked_account_by_subject(lodge: Session) -> None:
    subject = uuid.uuid4().hex
    user = _existing_user(lodge, _email(), auth_provider="google", external_id=subject)

    # Google reports a new address for the same account; the subject decides.
    signed_in = google_routes._sign_in(_google(_email(), subject), SignInContext(), REQUEST)

    assert signed_in.token.access_token
    assert "auth.google.linked" not in _verbs(lodge, user.id)


def test_google_starts_a_growth_trial_organization_for_a_new_person(lodge: Session) -> None:
    email = _email()
    identity = _google(email)

    signed_in = google_routes._sign_in(identity, _signup_context(), REQUEST)

    user = lodge.exec(select(User).where(User.email == email)).one()
    assert (user.auth_provider, user.external_id) == ("google", identity.subject)
    assert user.hashed_password is None
    assert user.is_admin is True
    tenant = lodge.get(Tenant, user.tenant_id)
    # A signup with no plan starts the cardless Growth trial.
    assert (tenant.plan, tenant.billing_state) == ("growth", "trialing")
    assert tenant.on_growth_trial
    row = lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).one()
    assert row.status == "provisioned"
    assert row.plan == "growth"
    assert row.tenant_id == tenant.id
    assert row.terms_version == CURRENT_TERMS_VERSION
    assert row.intended_workflow == IDEA
    assert (row.utm_source, row.utm_campaign) == ("newsletter", "launch")
    assert row.posthog_distinct_id == "a0000106-0000-4000-9000-000000000106"
    with principal_scope(FIXTURE_READER):
        conversation = lodge.exec(
            select(Conversation).where(Conversation.tenant_id == tenant.id)
        ).one()
    assert signed_in.landing_path.endswith(f"/research?conversation={conversation.id}")
    assert {"auth.google.signup", "login.success"} <= _verbs(lodge, user.id)


def test_google_new_person_without_an_idea_lands_on_guided_setup(lodge: Session) -> None:
    signed_in = google_routes._sign_in(_google(_email()), SignInContext(intent="signup"), REQUEST)
    assert "/research?conversation=" not in signed_in.landing_path
    assert signed_in.landing_path.endswith("/welcome")


def test_google_finishes_an_unfinished_email_signup(lodge: Session) -> None:
    from backend.tests.support.self_serve_signup import request_signup

    email = _email()
    row, _token = request_signup(lodge, email=email)
    lodge.commit()

    google_routes._sign_in(_google(email), SignInContext(intent="signup"), REQUEST)

    lodge.refresh(row)
    assert row.status == "provisioned"
    assert row.terms_version == CURRENT_TERMS_VERSION


@pytest.mark.parametrize("protection", ["two_step_enabled", "organization_sso"])
def test_google_refuses_accounts_with_stronger_sign_in(lodge: Session, protection: str) -> None:
    email = _email()
    user = _existing_user(lodge, email)
    if protection == "two_step_enabled":
        lodge.add(
            MfaCredential(
                user_id=user.id, secret_encrypted="x", confirmed_at=datetime.now(timezone.utc)
            )
        )
    else:
        lodge.add(
            TenantOidcConfig(
                tenant_id=user.tenant_id,
                provider_url="https://plant.okta.example",
                client_id="client",
                client_secret_encrypted="encrypted",
                enabled=True,
            )
        )
    lodge.commit()

    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(email), SignInContext(), REQUEST)

    assert refused.value.code == protection
    lodge.expire_all()
    assert lodge.get(User, user.id).external_id is None
    rejected = lodge.exec(
        select(AuditLog).where(
            AuditLog.event_type == "auth.google.rejected", AuditLog.actor_email == email
        )
    ).first()
    assert rejected is not None


def test_google_refuses_new_people_when_self_serve_is_off(
    lodge: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "self_serve_enabled", False)
    email = _email()

    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(email), _signup_context(), REQUEST)

    assert refused.value.code == "no_account"
    assert lodge.exec(select(User).where(User.email == email)).first() is None
    assert lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).first() is None


def test_google_refuses_an_email_that_already_finished_a_signup(lodge: Session) -> None:
    email = _email()
    lodge.add(
        SelfServeSignup(
            email=email,
            email_domain="gmail.com",
            display_name="Dana",
            company="Dana's organization",
            role="Not provided",
            team_size="unknown",
            country_code="ZZ",
            intended_workflow="",
            terms_version=CURRENT_TERMS_VERSION,
            terms_accepted_at=datetime.now(timezone.utc),
            token_hash=uuid.uuid4().hex,
            expires_at=datetime.now(timezone.utc),
            status="rejected",
        )
    )
    lodge.commit()

    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(email), SignInContext(), REQUEST)
    assert refused.value.code == "signup_refused"


def test_microsoft_starts_a_growth_trial_organization_for_a_new_person(lodge: Session) -> None:
    email = _email()
    identity = _microsoft(email)

    signed_in = microsoft_routes._sign_in(identity, _signup_context(), REQUEST)

    user = lodge.exec(select(User).where(User.email == email)).one()
    assert (user.auth_provider, user.external_id) == ("microsoft", identity.subject)
    assert lodge.get(Tenant, user.tenant_id).on_growth_trial
    row = lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).one()
    assert row.intended_workflow == IDEA
    assert row.utm_source == "newsletter"
    assert "/research?conversation=" in signed_in.landing_path
    assert "auth.microsoft.signup" in _verbs(lodge, user.id)


def test_microsoft_unverified_email_never_creates_an_account(lodge: Session) -> None:
    email = _email()

    with pytest.raises(MicrosoftAccountRefused) as refused:
        microsoft_routes._sign_in(_microsoft(email, verified=False), _signup_context(), REQUEST)

    assert refused.value.code == "email_unverified"
    assert lodge.exec(select(User).where(User.email == email)).first() is None
    assert lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).first() is None


def test_microsoft_unverified_email_never_links_an_account(lodge: Session) -> None:
    email = _email()
    user = _existing_user(lodge, email)

    with pytest.raises(MicrosoftAccountRefused) as refused:
        microsoft_routes._sign_in(_microsoft(email, verified=False), SignInContext(), REQUEST)

    assert refused.value.code == "email_unverified"
    lodge.expire_all()
    assert lodge.get(User, user.id).external_id is None


def test_google_signup_queues_the_chosen_use_case(
    lodge: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered = [{"key": "supplier_watch", "name": "Supplier watch", "description": "d"}]
    monkeypatch.setattr(
        "backend.modules.tenants.self_serve_use_cases.list_use_cases", lambda _session: offered
    )
    email = _email()
    context = SignInContext(
        intent="signup", signup=SignupContext(starting_use_case="supplier_watch")
    )

    signed_in = google_routes._sign_in(_google(email), context, REQUEST)

    assert signed_in.landing_path.endswith("/workspace")
    row = lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).one()
    assert (row.starting_use_case, row.starting_use_case_status) == ("supplier_watch", "pending")


def test_google_signup_with_a_use_case_lodge_does_not_offer_is_refused(lodge: Session) -> None:
    context = SignInContext(intent="signup", signup=SignupContext(starting_use_case="not-offered"))

    with pytest.raises(GoogleAccountRefused) as refused:
        google_routes._sign_in(_google(_email()), context, REQUEST)

    assert refused.value.code == "signup_refused"


def _plan_context(plan: str, interval: str | None = None) -> SignInContext:
    return SignInContext(intent="signup", signup=SignupContext(plan=plan_choice(plan, interval)))


def test_google_starter_signup_opens_starter_checkout(
    lodge: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    stripe = install_fake_stripe_checkout(monkeypatch)
    email = _email()

    signed_in = google_routes._sign_in(_google(email), _plan_context("starter", "year"), REQUEST)

    [checkout] = stripe.checkout_sessions_by_id.values()
    assert signed_in.checkout_url == checkout["url"]
    assert checkout["success_url"].endswith(signed_in.landing_path)
    assert checkout["cancel_url"] == checkout["success_url"]
    user = lodge.exec(select(User).where(User.email == email)).one()
    lodge.expire_all()
    tenant = lodge.get(Tenant, user.tenant_id)
    assert tenant.plan == "free"
    assert checkout["client_reference_id"] == str(tenant.id)
    row = lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).one()
    assert (row.plan, row.billing_interval) == ("starter", "year")
    assert row.terms_version == CURRENT_TERMS_VERSION


def test_google_starter_signup_lands_on_free_when_stripe_is_unavailable(
    lodge: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_accepting_admin(lodge)
    monkeypatch.setattr(settings, "stripe_secret_key", "")
    email = _email()

    signed_in = google_routes._sign_in(_google(email), _plan_context("starter"), REQUEST)

    assert signed_in.checkout_url is None
    assert signed_in.token.access_token
    user = lodge.exec(select(User).where(User.email == email)).one()
    lodge.expire_all()
    assert lodge.get(Tenant, user.tenant_id).plan == "free"
    row = lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).one()
    with principal_scope(FIXTURE_READER):
        alerts = lodge.exec(
            select(Notification).where(Notification.verb == CHECKOUT_FAILED_VERB)
        ).all()
    assert alerts
    assert all(alert.payload == {"signup_id": str(row.id), "plan": "starter"} for alert in alerts)


def test_microsoft_growth_signup_starts_the_cardless_trial(lodge: Session) -> None:
    email = _email()

    signed_in = microsoft_routes._sign_in(_microsoft(email), _plan_context("growth"), REQUEST)

    assert signed_in.checkout_url is None
    user = lodge.exec(select(User).where(User.email == email)).one()
    lodge.expire_all()
    tenant = lodge.get(Tenant, user.tenant_id)
    assert (tenant.plan, tenant.billing_state) == ("growth", "trialing")
    assert tenant.on_growth_trial
    trial = lodge.exec(select(GrowthTrial).where(GrowthTrial.tenant_id == tenant.id)).one()
    assert trial.email == email
    row = lodge.exec(select(SelfServeSignup).where(SelfServeSignup.email == email)).one()
    assert (row.plan, row.status) == ("growth", "provisioned")


def test_microsoft_growth_signup_stays_free_when_the_email_had_a_trial(lodge: Session) -> None:
    email = _email()
    now = datetime.now(timezone.utc)
    lodge.add(
        GrowthTrial(
            email=email,
            started_at=now,
            ends_at=now,
            ended_at=now,
            outcome="organization_deleted",
        )
    )
    lodge.commit()

    signed_in = microsoft_routes._sign_in(_microsoft(email), _plan_context("growth"), REQUEST)

    assert signed_in.token.access_token
    user = lodge.exec(select(User).where(User.email == email)).one()
    lodge.expire_all()
    tenant = lodge.get(Tenant, user.tenant_id)
    assert (tenant.plan, tenant.billing_state) == ("free", "active")


def test_an_existing_account_signing_in_from_the_pricing_page_keeps_its_plan(
    lodge: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    stripe = install_fake_stripe_checkout(monkeypatch)
    email = _email()
    user = _existing_user(lodge, email)

    signed_in = google_routes._sign_in(_google(email), _plan_context("starter"), REQUEST)

    assert signed_in.checkout_url is None
    assert signed_in.landing_path == "/"
    assert stripe.checkout_sessions_by_id == {}
    lodge.expire_all()
    assert lodge.get(User, user.id).auth_provider == "google"
