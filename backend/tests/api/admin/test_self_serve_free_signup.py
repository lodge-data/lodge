"""Free signup by email end to end: request, choose a password, signed in on the first page.

Every step goes through the real routes and the test database. Only the
outgoing email is captured instead of sent.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.local import verify_password
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.self_serve import CURRENT_TERMS_VERSION
from backend.modules.tenants.self_serve_welcome import deliver_welcome_emails
from backend.tests.support.self_serve_signup import (
    IDEA,
    configure_self_serve_signup,
    seed_free_ai_models,
    signup_tenants,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

PASSWORD = "correct horse battery"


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


def _request(client: TestClient, mailbox: dict, **fields: object) -> str:
    body = {"email": "alex@northstar.example", "terms_version": CURRENT_TERMS_VERSION, **fields}
    response = client.post("/api/self-serve/signup", json=body)
    assert response.status_code == 202, response.text
    return mailbox["verification"][-1]["token"]


def _verify(client: TestClient, token: str, **form: str):
    return client.post(
        "/api/self-serve/verify",
        params={"token": token},
        data={"password": PASSWORD, **form},
        follow_redirects=False,
    )


def _cookies(response) -> list[str]:
    return response.headers.get_list("set-cookie")


def test_email_signup_creates_a_free_organization_and_opens_the_first_chat(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    token = _request(
        client, mailbox, display_name="Alex Morgan", intended_workflow=IDEA, plan="free"
    )
    assert db_session.exec(signup_tenants()).all() == []

    page = client.get("/api/self-serve/verify", params={"token": token})
    assert page.status_code == 200
    assert "Choose a password" in page.text
    assert IDEA in page.text
    assert 'name="display_name"' not in page.text
    assert "form-action 'self'" in page.headers["content-security-policy"]
    # Showing the page consumes nothing.
    assert db_session.exec(signup_tenants()).all() == []

    response = _verify(client, token)

    assert response.status_code == 303, response.text
    cookies = _cookies(response)
    assert any(cookie.startswith("access_token=") for cookie in cookies)
    assert any(cookie.startswith("refresh_token=") for cookie in cookies)
    user = db_session.exec(select(User).where(User.email == "alex@northstar.example")).one()
    assert user.display_name == "Alex Morgan"
    assert user.is_admin is True
    assert verify_password(PASSWORD, user.hashed_password)
    tenant = db_session.get(Tenant, user.tenant_id)
    assert tenant.plan == "free"
    assert tenant.billing_state == "active"
    conversation = db_session.exec(
        select(Conversation).where(Conversation.tenant_id == tenant.id)
    ).one()
    location = urlparse(response.headers["location"])
    assert location.path.endswith("/research")
    assert parse_qs(location.query) == {"conversation": [str(conversation.id)]}
    [message] = db_session.exec(
        select(Message).where(Message.conversation_id == conversation.id)
    ).all()
    assert message.content == IDEA
    row = db_session.exec(select(SelfServeSignup).where(SelfServeSignup.tenant_id == tenant.id)).one()
    assert (row.status, row.plan) == ("provisioned", "free")

    # The welcome email goes out once.
    assert deliver_welcome_emails(db_session) == 1
    assert deliver_welcome_emails(db_session) == 0
    [welcome] = mailbox["welcome"]
    assert welcome["to"] == "alex@northstar.example"
    assert "trial" not in welcome["text"].lower()
    assert "card" not in welcome["text"].lower()


def test_signup_without_a_name_asks_for_one_on_the_password_page(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    token = _request(client, mailbox)

    page = client.get("/api/self-serve/verify", params={"token": token})
    assert 'name="display_name"' in page.text
    assert "<blockquote>" not in page.text

    missing = _verify(client, token)
    assert missing.status_code == 422
    assert db_session.exec(signup_tenants()).all() == []

    response = _verify(client, token, display_name="Alex Morgan")

    assert response.status_code == 303
    assert urlparse(response.headers["location"]).path.endswith("/setup")
    user = db_session.exec(select(User).where(User.email == "alex@northstar.example")).one()
    assert user.display_name == "Alex Morgan"
    assert db_session.get(Tenant, user.tenant_id).name == "Alex Morgan's organization"


def test_a_chosen_use_case_lands_on_the_workspace(
    client: TestClient, db_session: Session, mailbox: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered = [{"key": "supplier_watch", "name": "Supplier watch", "description": "d"}]
    monkeypatch.setattr(
        "backend.modules.tenants.self_serve_use_cases.list_use_cases", lambda _session: offered
    )
    token = _request(
        client, mailbox, display_name="Alex Morgan", starting_use_case="supplier_watch"
    )

    response = _verify(client, token)

    assert response.status_code == 303
    assert urlparse(response.headers["location"]).path.endswith("/workspace")
    row = db_session.exec(
        select(SelfServeSignup).where(SelfServeSignup.email == "alex@northstar.example")
    ).one()
    assert row.starting_use_case == "supplier_watch"
    assert row.starting_use_case_status == "pending"


@pytest.mark.parametrize("password", ["short", "x" * 73])
def test_a_password_lodge_cannot_use_creates_nothing(
    client: TestClient, db_session: Session, mailbox: dict, password: str
) -> None:
    token = _request(
        client, mailbox, display_name="Alex Morgan", intended_workflow=IDEA, plan="free"
    )

    response = client.post(
        "/api/self-serve/verify",
        params={"token": token},
        data={"password": password},
        follow_redirects=False,
    )

    assert response.status_code == 422
    assert 'role="alert"' in response.text
    assert IDEA in response.text
    assert not any(cookie.startswith("access_token=") for cookie in _cookies(response))
    assert db_session.exec(signup_tenants()).all() == []
    # The link still works after a refused password.
    assert _verify(client, token).status_code == 303


def test_a_used_link_cannot_create_a_second_organization(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    token = _request(client, mailbox, display_name="Alex Morgan")
    assert _verify(client, token).status_code == 303

    replay = _verify(client, token)

    assert replay.status_code == 400
    assert "This link does not work." in replay.text
    assert len(db_session.exec(signup_tenants()).all()) == 1
    assert client.get("/api/self-serve/verify", params={"token": token}).status_code == 400


def test_an_expired_link_creates_nothing(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    from datetime import datetime, timedelta, timezone

    token = _request(client, mailbox, display_name="Alex Morgan")
    row = db_session.exec(
        select(SelfServeSignup).where(SelfServeSignup.email == "alex@northstar.example")
    ).one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.add(row)
    db_session.commit()

    assert client.get("/api/self-serve/verify", params={"token": token}).status_code == 400
    assert _verify(client, token).status_code == 400
    assert db_session.exec(signup_tenants()).all() == []


def test_an_email_that_already_has_an_account_is_sent_to_sign_in(
    client: TestClient, db_session: Session, mailbox: dict
) -> None:
    token = _request(client, mailbox, display_name="Alex Morgan")
    db_session.add(
        User(email="alex@northstar.example", display_name="Alex", is_active=True)
    )
    db_session.commit()

    response = _verify(client, token)

    assert response.status_code == 422
    assert "Sign in instead." in response.text
    assert db_session.exec(signup_tenants()).all() == []
