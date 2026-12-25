"""What happens around and after a Free signup: dependencies, the credit retry sweep,
the welcome email, password resets for self-serve admins and the first chat.

Organizations are created through the real email signup routes on the test
database. Outgoing email is captured instead of sent.
"""

from __future__ import annotations

import re

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.local import hash_password, verify_password
from backend.core.auth.password_setup import hash_setup_token
from backend.models.access.password_tokens import PasswordSetupToken
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.communications.notifications import Notification
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.onboarding_email import send_self_serve_verification_email
from backend.modules.tenants.locales import SUPPORTED_LOCALES
from backend.modules.tenants.self_serve import (
    CURRENT_TERMS_VERSION,
    SelfServeUnavailableError,
    assert_self_serve_ready,
)
from backend.modules.tenants.self_serve_credits import retry_free_ai_credits
from backend.modules.tenants.self_serve_welcome import (
    deliver_welcome_emails,
    run_scheduled_welcome_emails,
)
from backend.tests.support.self_serve_signup import (
    ACCEPTING_ADMIN_ID,
    IDEA,
    configure_self_serve_signup,
    register_accepting_admin,
    seed_free_ai_models,
    signup_tenants,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

EMAIL = "signup@example.org"
PASSWORD = "correct horse battery"
RESET = "/api/auth/password-reset"
SET = "/api/auth/password-setup"


@pytest.fixture
def mail(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, session_factory, redis_client
) -> dict[str, list]:
    configure_self_serve_signup(monkeypatch)
    seed_free_ai_models(db_session, monkeypatch)
    monkeypatch.setattr("backend.app_database.session_factory", session_factory)
    sent: dict[str, list] = {"verification": [], "outgoing": []}
    monkeypatch.setattr(
        "backend.api.self_serve.send_self_serve_verification_email",
        lambda _session, **kwargs: sent["verification"].append(kwargs),
    )
    monkeypatch.setattr(
        "backend.modules.communications.onboarding_email.send_resend_email",
        lambda **kwargs: sent["outgoing"].append(kwargs),
    )
    return sent


def _sign_up(client: TestClient, session: Session, mail: dict, **fields: object) -> SelfServeSignup:
    body = {
        "email": EMAIL,
        "display_name": "Alex Morgan",
        "terms_version": CURRENT_TERMS_VERSION,
        **fields,
    }
    assert client.post("/api/self-serve/signup", json=body).status_code == 202
    token = mail["verification"][-1]["token"]
    response = client.post(
        "/api/self-serve/verify",
        params={"token": token},
        data={"password": PASSWORD},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    # A new browser for whatever the test does next: no signed-in session.
    client.cookies.clear()
    session.expire_all()
    return session.exec(select(SelfServeSignup).where(SelfServeSignup.email == EMAIL)).one()


def _age(session: Session, row: SelfServeSignup) -> None:
    row.updated_at = datetime.now(timezone.utc) - timedelta(minutes=7)
    session.add(row)
    session.commit()


@pytest.mark.parametrize("problem", ["key", "chat", "price", "embedding", "cors"])
def test_signup_refuses_until_every_dependency_is_configured(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    configure_self_serve_signup(monkeypatch, real_credits=True)
    seed_free_ai_models(db_session, monkeypatch)
    sent: list = []
    monkeypatch.setattr(
        "backend.api.self_serve.send_self_serve_verification_email",
        lambda _session, **kwargs: sent.append(kwargs),
    )
    assert_self_serve_ready(db_session)
    if problem == "key":
        monkeypatch.setattr(settings, "provider_azure_openai_api_key", "")
    elif problem == "cors":
        monkeypatch.setattr(settings, "cors_origins", ["https://lodgeplatform.com"])
    else:
        model = "text-embedding-3-small" if problem == "embedding" else "gpt-6.1-terra"
        row = db_session.exec(select(LLMModel).where(LLMModel.model_id == model)).first()
        if problem == "chat":
            row.enabled = False
        else:
            row.input_price_per_1m = None
        db_session.flush()

    with pytest.raises(SelfServeUnavailableError):
        assert_self_serve_ready(db_session)
    response = client.post(
        "/api/self-serve/signup",
        json={"email": EMAIL, "terms_version": CURRENT_TERMS_VERSION},
    )
    assert response.status_code == 503
    assert sent == []


def test_a_credit_outage_still_creates_the_organization_and_the_sweep_grants_it(
    client: TestClient, db_session: Session, mail: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_accepting_admin(db_session)
    with monkeypatch.context() as outage:
        outage.setattr(settings, "provider_azure_openai_api_key", "")
        row = _sign_up(client, db_session, mail, plan="free")
        db_session.expire_all()
        row = db_session.get(SelfServeSignup, row.id)
        tenant = db_session.get(Tenant, row.tenant_id)
        assert (tenant.plan, row.status) == ("free", "provisioned")
        assert row.credit_grant_error and row.credit_alerted

        _age(db_session, row)
        assert retry_free_ai_credits(db_session) == {"retry": 1}
        notices = db_session.exec(
            select(Notification).where(Notification.verb == "tenant.signup.credits_failed")
        ).all()
        # One alert for the outage, however often the sweep retries.
        assert len({notice.event_id for notice in notices}) == 1
        assert {n.delivery for n in notices if n.user_id == ACCEPTING_ADMIN_ID} == {
            "in_app",
            "email",
        }
        assert row.user_id not in {notice.user_id for notice in notices}

    _age(db_session, row)
    assert retry_free_ai_credits(db_session) == {"granted": 1}
    db_session.refresh(row)
    assert row.credit_grant_error is None
    db_session.refresh(tenant)
    funding = tenant.settings_json["ai_funding"]
    assert funding["included_monthly_usd"] == 5
    assert funding["after_allowance"] == "customer_key"
    _age(db_session, row)
    assert retry_free_ai_credits(db_session) == {}


def test_a_growth_trial_whose_credit_was_refused_is_granted_by_the_sweep(
    client: TestClient, db_session: Session, mail: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as outage:
        outage.setattr(settings, "provider_azure_openai_api_key", "")
        row = _sign_up(client, db_session, mail, plan="growth")
    db_session.expire_all()
    row = db_session.get(SelfServeSignup, row.id)
    tenant = db_session.get(Tenant, row.tenant_id)
    assert tenant.on_growth_trial
    assert row.credit_grant_error

    _age(db_session, row)
    assert retry_free_ai_credits(db_session) == {"granted": 1}
    db_session.refresh(tenant)
    assert tenant.settings_json["ai_funding"]["after_allowance"] == "customer_key"
    assert tenant.on_growth_trial


def test_an_organization_that_now_pays_drops_out_of_the_credit_sweep(
    client: TestClient, db_session: Session, mail: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as outage:
        outage.setattr(settings, "provider_azure_openai_api_key", "")
        row = _sign_up(client, db_session, mail, plan="free")
    db_session.expire_all()
    row = db_session.get(SelfServeSignup, row.id)
    tenant = db_session.get(Tenant, row.tenant_id)
    tenant.plan = "starter"
    tenant.stripe_subscription_id = "sub_paid"
    db_session.add(tenant)
    _age(db_session, row)

    assert retry_free_ai_credits(db_session) == {"not_free": 1}
    db_session.refresh(row)
    assert row.credit_grant_error is None


def test_a_refused_welcome_email_is_retried_on_the_next_sweep(
    client: TestClient, db_session: Session, mail: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _sign_up(client, db_session, mail)
    with monkeypatch.context() as outage:

        def _refuse(**_kwargs):
            raise EmailDeliveryError("provider down")

        outage.setattr("backend.modules.communications.onboarding_email.send_resend_email", _refuse)
        assert deliver_welcome_emails(db_session) == 0
    db_session.refresh(row)
    assert row.welcome_email_sent_at is None

    assert run_scheduled_welcome_emails(db_session) == {"sent": 1}
    [welcome] = mail["outgoing"]
    assert welcome["to"] == EMAIL
    assert f"/projects/{row.project_id}/" in welcome["text"]
    assert run_scheduled_welcome_emails(db_session) == {"sent": 0}


def test_an_operator_accepted_request_never_gets_the_self_serve_welcome(
    db_session: Session, mail: dict
) -> None:
    from backend.modules.tenants.self_serve_managed import accept_and_provision
    from backend.tests.support.self_serve_signup import (
        ACCEPTING_ADMIN_EMAIL,
        legacy_verified_request,
    )

    register_accepting_admin(db_session)
    signup = legacy_verified_request(db_session)
    signup.plan = "growth"
    db_session.add(signup)
    db_session.commit()
    accept_and_provision(
        db_session,
        signup_id=signup.id,
        accepted_by_user_id=ACCEPTING_ADMIN_ID,
        accepted_by_email=ACCEPTING_ADMIN_EMAIL,
    )

    assert deliver_welcome_emails(db_session) == 0
    assert mail["outgoing"] == []


def test_a_failing_analytics_emit_never_blocks_provisioning(
    client: TestClient, db_session: Session, mail: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _broken(**_kwargs):
        raise RuntimeError("analytics down")

    monkeypatch.setattr(
        "backend.modules.tenants.self_serve_provision.analytics_events.workspace_provisioned",
        _broken,
    )

    row = _sign_up(client, db_session, mail)

    assert row.status == "provisioned"
    assert len(db_session.exec(signup_tenants()).all()) == 1


def test_the_first_chat_resumes_from_the_signup_idea(
    client: TestClient, db_session: Session, mail: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.api.research.contracts import StreamRequest
    from backend.api.research.turn_input import prepare_turn_input
    from backend.core.db.session import get_session

    row = _sign_up(client, db_session, mail, intended_workflow=IDEA)
    conversation = db_session.exec(
        select(Conversation).where(Conversation.user_id == row.user_id)
    ).one()
    assert conversation.project_id == row.project_id
    monkeypatch.setattr("backend.api.research.router._session_factory", get_session)
    request = StreamRequest(
        question="",
        project_id=row.project_id,
        conversation_id=conversation.id,
        resume_checkpoint=True,
    )

    history, _, message_id = prepare_turn_input(request, conversation.id, resume_checkpoint=True)

    assert history == [{"role": "user", "content": IDEA}]
    assert message_id is None


def _reset_link(client: TestClient, mail: dict):
    response = client.post(RESET, json={"email": EMAIL.upper()})
    assert response.status_code == 202
    assert response.json() == client.post(RESET, json={"email": "unknown@example.org"}).json()
    message = mail["outgoing"].pop()
    assert message["to"] == EMAIL
    return urlsplit(message["text"].split("\n\n")[1])


def test_a_self_serve_admin_resets_their_password_and_old_sessions_end(
    client: TestClient, db_session: Session, mail: dict
) -> None:
    from backend.core.auth.sessions import record_session

    row = _sign_up(client, db_session, mail)
    user = db_session.get(User, row.user_id)
    previous = record_session(
        db_session,
        user_id=user.id,
        refresh_token="old-session",
        user_agent=None,
        ip_address=None,
        auth_method="local",
    )
    url = _reset_link(client, mail)
    assert url.path == "/set-password"
    token = parse_qs(url.fragment)["token"][0]
    saved = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.token_hash == hash_setup_token(token))
    ).one()
    assert saved.delivered_via_email

    data = {"token": token, "password": "changed password"}
    assert client.post(SET, json=data).status_code == 200
    assert client.post(SET, json=data).status_code == 400
    db_session.refresh(user)
    assert verify_password("changed password", user.hashed_password)
    db_session.refresh(previous)
    assert previous.revoked_at is not None


def test_an_expired_reset_link_is_refused_and_resets_are_limited(
    client: TestClient, db_session: Session, mail: dict
) -> None:
    _sign_up(client, db_session, mail)
    url = _reset_link(client, mail)
    token = parse_qs(url.fragment)["token"][0]
    saved = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.token_hash == hash_setup_token(token))
    ).one()
    saved.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    assert client.post(SET, json={"token": token, "password": "another password"}).status_code == (
        400
    )
    for _ in range(2):
        assert client.post(RESET, json={"email": EMAIL}).status_code == 202
    assert client.post(RESET, json={"email": EMAIL}).status_code == 429
    assert client.post(RESET, json={"email": "other@example.org"}).status_code == 429


def test_using_one_reset_link_invalidates_the_others(
    client: TestClient, db_session: Session, mail: dict
) -> None:
    _sign_up(client, db_session, mail)
    links = [parse_qs(_reset_link(client, mail).fragment)["token"][0] for _ in range(2)]

    statuses = [
        client.post(SET, json={"token": token, "password": "secure new password"}).status_code
        for token in links
    ]

    assert statuses == [200, 400]


def test_a_failed_reset_delivery_is_private_and_a_retry_works(
    client: TestClient, db_session: Session, mail: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _sign_up(client, db_session, mail)
    user = db_session.get(User, row.user_id)
    user.hashed_password = hash_password("previous password")
    db_session.commit()
    with monkeypatch.context() as outage:

        def _fail(**_kwargs):
            raise RuntimeError("delivery failed")

        outage.setattr("backend.modules.communications.onboarding_email.send_resend_email", _fail)
        response = client.post(RESET, json={"email": EMAIL})
        assert response.status_code == 202
        assert mail["outgoing"] == []

    url = _reset_link(client, mail)
    assert not url.query
    token = parse_qs(url.fragment)["token"][0]
    assert client.post(SET, json={"token": token, "password": "changed password"}).status_code == (
        200
    )


@pytest.mark.parametrize("blocked", ["inactive", "google", "system", "oidc"])
def test_no_reset_link_goes_to_people_who_cannot_use_one(
    client: TestClient,
    db_session: Session,
    mail: dict,
    monkeypatch: pytest.MonkeyPatch,
    blocked: str,
) -> None:
    row = _sign_up(client, db_session, mail)
    user = db_session.get(User, row.user_id)
    if blocked == "google":
        # Signed up with Google: Google is their way in, not a Lodge password.
        user.auth_provider, user.external_id = "google", "google-subject"
    elif blocked == "inactive":
        user.is_active = False
    elif blocked == "system":
        register_accepting_admin(db_session)
        user = db_session.get(User, ACCEPTING_ADMIN_ID)
    else:
        monkeypatch.setattr(settings, "oidc_enabled", True)
        monkeypatch.setattr(settings, "entitlement_sso_enabled", True)
    db_session.commit()

    response = client.post(RESET, json={"email": user.email})

    assert response.status_code == 202
    assert response.json() == client.post(RESET, json={"email": "missing@example.org"}).json()
    assert mail["outgoing"] == []


def test_the_verification_email_reads_well_in_every_locale(db_session: Session, mail: dict) -> None:
    for locale in SUPPORTED_LOCALES:
        send_self_serve_verification_email(
            db_session,
            email=EMAIL,
            locale=locale,
            token="test-token",
            expires_at=datetime.now(timezone.utc),
        )
    assert len({message["subject"] for message in mail["outgoing"]}) == len(SUPPORTED_LOCALES)
    send_self_serve_verification_email(
        db_session,
        email=EMAIL,
        locale="fr-FR",
        token="test-token",
        expires_at=datetime.now(timezone.utc),
    )
    assert mail["outgoing"][-1]["subject"].startswith("Confirmez")
    for message in mail["outgoing"]:
        assert "token=test-token" in message["text"]
        # Signup says nothing about trials, cards, credits or limits.
        # No trial length or price. The link's expiry time may hold a 14
        # (20:14, the 14th), so only a standalone 14 counts.
        assert not re.search(r"(?<![\d:/.-])14(?![\d:/.-])", message["text"])
        assert "$" not in message["text"]
        assert "—" not in message["subject"] + message["text"]
    english = next(m for m in mail["outgoing"] if m["subject"].startswith("Confirm your"))
    for word in ("trial", "card", "credit", "limit"):
        assert word not in english["text"].lower()


def test_the_followup_jobs_run_every_minute() -> None:
    from backend.core.ops.scheduled_tasks.registry_self_serve import self_serve_tasks

    tasks = {task.handler: task for task in self_serve_tasks(settings)}
    credits, welcome = tasks[retry_free_ai_credits], tasks[run_scheduled_welcome_emails]
    assert credits.cron == welcome.cron == "*/1 * * * *"
    # Granting credits touches AI funding settings, so it runs on the worker.
    assert credits.runs_on_worker
