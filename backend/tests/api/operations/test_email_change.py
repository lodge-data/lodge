"""Changing a login email: by the person, by their administrator, and every way a link can fail."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.google.accounts import resolve_google_user
from backend.core.auth.google.signin import GoogleIdentity
from backend.core.auth.local import hash_password
from backend.core.auth.reauth import issue_reauth_token
from backend.core.auth.tokens import issue_token_pair
from backend.models.access.email_change_requests import EmailChangeRequest
from backend.models.access.password_tokens import PasswordSetupToken
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.tenants.tenants import Tenant

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("redis_client", "async_redis")]

PASSWORD = "test-password-1234"
TENANT_A = uuid.UUID("aaaaaaaa-1111-4000-8000-0000000000e1")
TENANT_B = uuid.UUID("bbbbbbbb-2222-4000-8000-0000000000e2")


@pytest.fixture(autouse=True)
def tenants(db_session: Session) -> None:
    db_session.add(Tenant(id=TENANT_A, name="Tenant A", slug="email-change-a"))
    db_session.add(Tenant(id=TENANT_B, name="Tenant B", slug="email-change-b"))
    db_session.commit()


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    import backend.modules.communications.email_change_email as email_change_email
    from backend.config import settings

    monkeypatch.setattr(settings, "platform_email_api_key", "re_sentinel_test_key")
    monkeypatch.setattr(settings, "platform_email_from_address", "noreply@lodgeplatform.test")
    monkeypatch.setattr(settings, "frontend_url", "https://lodge.test")
    sent: list[dict] = []
    monkeypatch.setattr(
        email_change_email,
        "send_resend_email",
        lambda **kwargs: sent.append(kwargs) or {"provider": "resend"},
    )
    return sent


def _address() -> str:
    return f"person-{uuid.uuid4().hex[:8]}@example.test"


def _user(
    session: Session,
    *,
    tenant_id: uuid.UUID = TENANT_A,
    is_admin: bool = False,
    password: str | None = PASSWORD,
    **fields: object,
) -> User:
    email = _address()
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password(password) if password else None,
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant_id,
        **fields,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _signed_in(client: TestClient, user: User) -> str:
    token = issue_token_pair(user).access_token
    client.headers.update({"Authorization": f"Bearer {token}"})
    return token


def _token_in(message: dict) -> str:
    line = next(part for part in message["text"].split() if "/confirm-email#token=" in part)
    assert line.startswith("https://lodge.test/confirm-email#token=")
    return unquote(line.split("#token=", 1)[1])


def _request(client: TestClient, new_email: str, **body: object):
    return client.post(
        "/api/auth/email-change",
        json={"new_email": new_email, "current_password": PASSWORD, **body},
    )


def _confirm(client: TestClient, token: str):
    client.headers.pop("Authorization", None)
    return client.post("/api/auth/email-change/confirm", json={"token": token})


def test_self_change_confirms_by_link_notifies_old_address_and_signs_out_everywhere(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    old_email = user.email
    old_access = _signed_in(client, user)
    new_email = _address()

    wrong = client.post(
        "/api/auth/email-change", json={"new_email": new_email, "current_password": "nope-nope"}
    )
    assert wrong.status_code == 403
    assert wrong.json()["detail"]["code"] == "reauth_failed"
    assert outbox == []

    started = _request(client, new_email.upper())
    assert started.status_code == 200, started.text
    assert started.json()["pending"]["new_email"] == new_email
    assert started.json()["pending"]["requested_by_administrator"] is False
    assert client.get("/api/auth/email-change").json()["pending"]["new_email"] == new_email
    assert outbox[0]["to"] == new_email
    token = _token_in(outbox[0])
    row = db_session.exec(
        select(EmailChangeRequest).where(EmailChangeRequest.user_id == user.id)
    ).one()
    assert row.token_hash != token and token not in row.token_hash

    confirmed = _confirm(client, token)

    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json() == {"email": new_email}
    db_session.expire_all()
    changed = db_session.get(User, user.id)
    assert changed.email == new_email
    assert changed.email_verified_at is not None
    notice = outbox[-1]
    assert notice["to"] == old_email
    assert old_email in notice["text"] and new_email in notice["text"]
    assert "http" not in notice["text"]
    client.headers.update({"Authorization": f"Bearer {old_access}"})
    assert client.get("/api/auth/me").status_code == 401
    client.headers.pop("Authorization")
    assert (
        client.post("/api/auth/login", json={"email": old_email, "password": PASSWORD}).status_code
        == 401
    )
    # Revocation rejects tokens issued in its own epoch second; a person signs in later.
    time.sleep(1.1)
    login = client.post("/api/auth/login", json={"email": new_email, "password": PASSWORD})
    assert login.status_code == 200, login.text
    events = set(
        db_session.exec(select(AuditLog.event_type).where(AuditLog.target_id == str(user.id))).all()
    )
    assert {"auth.email_change.requested", "auth.email_change.confirmed"} <= events


def test_a_used_link_says_so(client: TestClient, db_session: Session, outbox: list[dict]) -> None:
    user = _user(db_session)
    _signed_in(client, user)
    _request(client, _address())
    token = _token_in(outbox[0])
    assert _confirm(client, token).status_code == 200

    again = _confirm(client, token)

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "used"


def test_an_expired_link_says_so_and_changes_nothing(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    _signed_in(client, user)
    _request(client, _address())
    row = db_session.exec(
        select(EmailChangeRequest).where(EmailChangeRequest.user_id == user.id)
    ).one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.add(row)
    db_session.commit()

    expired = _confirm(client, _token_in(outbox[0]))

    assert expired.status_code == 410
    assert expired.json()["detail"]["code"] == "expired"
    db_session.expire_all()
    assert db_session.get(User, user.id).email == user.email
    _signed_in(client, user)
    assert client.get("/api/auth/email-change").json()["pending"] is None


def test_a_new_request_replaces_the_pending_one(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    _signed_in(client, user)
    _request(client, _address())
    second_address = _address()
    _request(client, second_address)

    first = _confirm(client, _token_in(outbox[0]))

    assert first.status_code == 409
    assert first.json()["detail"]["code"] == "withdrawn"
    pending = db_session.exec(
        select(EmailChangeRequest).where(
            EmailChangeRequest.user_id == user.id, EmailChangeRequest.status == "pending"
        )
    ).all()
    assert [row.new_email for row in pending] == [second_address]


def test_cancelling_withdraws_the_link(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    _signed_in(client, user)
    _request(client, _address())

    assert client.delete("/api/auth/email-change").status_code == 204
    assert client.get("/api/auth/email-change").json()["pending"] is None
    assert client.delete("/api/auth/email-change").status_code == 404
    cancelled = _confirm(client, _token_in(outbox[0]))

    assert cancelled.json()["detail"]["code"] == "withdrawn"


def test_an_address_with_an_account_gets_a_notice_not_a_link_and_the_requester_learns_nothing(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    holder = _user(db_session, tenant_id=TENANT_B)
    user = _user(db_session)
    _signed_in(client, user)

    taken = _request(client, holder.email.upper())
    free = _request(client, _address())

    assert taken.status_code == free.status_code == 200
    assert taken.json().keys() == free.json().keys()
    assert taken.json()["pending"]["new_email"] == holder.email
    assert outbox[0]["to"] == holder.email
    assert "/confirm-email" not in outbox[0]["text"]
    assert "/confirm-email#token=" in outbox[1]["text"]


def test_an_address_taken_after_the_request_is_refused_at_the_link(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    _signed_in(client, user)
    new_email = _address()
    _request(client, new_email)
    db_session.add(User(email=new_email, display_name="Late", tenant_id=TENANT_B))
    db_session.commit()

    refused = _confirm(client, _token_in(outbox[0]))

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "taken"
    db_session.expire_all()
    assert db_session.get(User, user.id).email == user.email


def test_an_address_taken_at_the_moment_of_the_write_is_refused_by_the_database(
    client: TestClient,
    db_session: Session,
    outbox: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.core.auth.email_change as email_change

    user = _user(db_session)
    _signed_in(client, user)
    new_email = _address()
    _request(client, new_email)
    db_session.add(User(email=new_email, display_name="Racer", tenant_id=TENANT_B))
    db_session.commit()
    # The holder appears only after the confirm looked: the unique index refuses the write.
    monkeypatch.setattr(email_change, "user_with_email", lambda session, email: None)

    refused = _confirm(client, _token_in(outbox[0]))

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "taken"
    db_session.expire_all()
    assert db_session.get(User, user.id).email == user.email


def test_the_current_email_and_invalid_addresses_are_refused(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    _signed_in(client, user)

    same = _request(client, user.email.upper())
    invalid = _request(client, "not-an-address")

    assert same.status_code == 400 and same.json()["detail"]["code"] == "same_email"
    assert invalid.status_code == 400 and invalid.json()["detail"]["code"] == "invalid_email"
    assert outbox == []


def test_unknown_link_is_invalid(client: TestClient, outbox: list[dict]) -> None:
    unknown = _confirm(client, "x" * 43)

    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "invalid"


@pytest.mark.parametrize("provider", ["oidc", "saml"])
def test_single_sign_on_accounts_are_refused_clearly(
    client: TestClient, db_session: Session, outbox: list[dict], provider: str
) -> None:
    user = _user(db_session, auth_provider=provider, external_id=uuid.uuid4().hex)
    _signed_in(client, user)

    status_body = client.get("/api/auth/email-change").json()
    refused = _request(client, _address())

    assert "single sign-on" in status_body["refusal"]
    assert status_body["reauth_method"] is None
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "not_changeable"


def test_a_google_only_account_confirms_with_a_fresh_sign_in_and_keeps_signing_in(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    subject = uuid.uuid4().hex
    user = _user(db_session, password=None, auth_provider="google", external_id=subject)
    _signed_in(client, user)
    new_email = _address()
    assert client.get("/api/auth/email-change").json()["reauth_method"] == "google"

    without = client.post("/api/auth/email-change", json={"new_email": new_email})
    proof = issue_reauth_token(user, "google")
    started = client.post(
        "/api/auth/email-change", json={"new_email": new_email, "reauth_token": proof}
    )
    replayed = client.post(
        "/api/auth/email-change", json={"new_email": _address(), "reauth_token": proof}
    )

    assert without.status_code == 403
    assert started.status_code == 200, started.text
    assert replayed.status_code == 403
    assert _confirm(client, _token_in(outbox[0])).status_code == 200
    db_session.expire_all()
    signed_in, linked_now = resolve_google_user(
        db_session,
        GoogleIdentity(
            subject=subject, email=user.email, display_name="Same Person", hosted_domain=None
        ),
    )
    assert (signed_in.id, signed_in.email, linked_now) == (user.id, new_email, False)


def test_a_proof_for_someone_else_is_refused(client: TestClient, db_session: Session) -> None:
    user = _user(db_session, password=None, auth_provider="google", external_id="sub-a")
    other = _user(db_session, password=None, auth_provider="google", external_id="sub-b")
    _signed_in(client, user)

    for_someone_else = client.post(
        "/api/auth/email-change",
        json={"new_email": _address(), "reauth_token": issue_reauth_token(other, "google")},
    )
    for_another_provider = client.post(
        "/api/auth/email-change",
        json={"new_email": _address(), "reauth_token": issue_reauth_token(user, "microsoft")},
    )

    assert for_someone_else.status_code == for_another_provider.status_code == 403


def test_confirming_kills_unused_password_setup_links_sent_to_the_old_address(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    link = PasswordSetupToken(
        user_id=user.id,
        token_hash=uuid.uuid4().hex,
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db_session.add(link)
    db_session.commit()
    _signed_in(client, user)
    _request(client, _address())

    assert _confirm(client, _token_in(outbox[0])).status_code == 200

    db_session.expire_all()
    assert db_session.get(PasswordSetupToken, link.id).used_at is not None


def test_administrator_starts_a_change_the_member_confirms(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    admin = _user(db_session, is_admin=True)
    member = _user(db_session)
    _signed_in(client, admin)
    new_email = _address()

    started = client.post(
        f"/api/admin/users/{member.id}/email-change", json={"new_email": new_email}
    )

    assert started.status_code == 200, started.text
    assert started.json()["new_email"] == new_email
    assert outbox[0]["to"] == new_email
    assert "administrator" in outbox[0]["text"]
    db_session.expire_all()
    assert db_session.get(User, member.id).email == member.email
    _signed_in(client, member)
    pending = client.get("/api/auth/email-change").json()["pending"]
    assert pending["requested_by_administrator"] is True
    assert _confirm(client, _token_in(outbox[0])).status_code == 200
    db_session.expire_all()
    assert db_session.get(User, member.id).email == new_email


def test_administrator_cannot_reach_another_organizations_member(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    admin = _user(db_session, is_admin=True, tenant_id=TENANT_A)
    outsider = _user(db_session, tenant_id=TENANT_B)
    _signed_in(client, admin)

    refused = client.post(
        f"/api/admin/users/{outsider.id}/email-change", json={"new_email": _address()}
    )

    assert refused.status_code == 404
    assert outbox == []
    assert (
        db_session.exec(
            select(EmailChangeRequest).where(EmailChangeRequest.user_id == outsider.id)
        ).first()
        is None
    )


def test_members_cannot_start_changes_for_others_or_administrators_for_themselves(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    member = _user(db_session)
    colleague = _user(db_session)
    admin = _user(db_session, is_admin=True)

    _signed_in(client, member)
    as_member = client.post(
        f"/api/admin/users/{colleague.id}/email-change", json={"new_email": _address()}
    )
    _signed_in(client, admin)
    as_self = client.post(
        f"/api/admin/users/{admin.id}/email-change", json={"new_email": _address()}
    )

    assert as_member.status_code == 403
    assert as_self.status_code == 400
    assert outbox == []


def test_requests_are_rate_limited(
    client: TestClient, db_session: Session, outbox: list[dict]
) -> None:
    user = _user(db_session)
    _signed_in(client, user)

    answers = [_request(client, _address()).status_code for _ in range(11)]

    assert answers[:10] == [200] * 10
    assert answers[10] == 429


def test_without_email_delivery_nothing_is_left_pending(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "platform_email_api_key", "")
    user = _user(db_session)
    _signed_in(client, user)

    refused = _request(client, _address())

    assert refused.status_code == 503
    assert (
        db_session.exec(
            select(EmailChangeRequest).where(EmailChangeRequest.user_id == user.id)
        ).first()
        is None
    )
