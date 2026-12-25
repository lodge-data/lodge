from __future__ import annotations

import base64
import uuid
from email import message_from_bytes

import pytest
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import decrypt_credentials
from backend.models.access.user_email_identity import UserEmailIdentity
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.user_email_identity import (
    RESEND_API_KEY,
    EmailIdentityError,
    clear_user_email_identity,
    get_user_email_account,
    get_user_email_identity,
    send_personal_email,
    set_user_email_account,
    set_user_email_identity,
    set_user_email_secret,
)
from backend.tests.support.gmail_login import fake_google, gmail_login


def test_missing_identity_reads_as_empty(db_session: Session, admin_user) -> None:
    identity = get_user_email_identity(db_session, admin_user.id)
    assert identity.from_address is None
    assert identity.reply_to is None


def test_set_then_get_round_trips(db_session: Session, admin_user) -> None:
    set_user_email_identity(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        from_address="ansel@parish.example",
        reply_to="ansel-replies@parish.example",
    )
    db_session.commit()
    identity = get_user_email_identity(db_session, admin_user.id)
    assert identity.from_address == "ansel@parish.example"
    assert identity.reply_to == "ansel-replies@parish.example"


def test_update_overwrites_and_clears_blank_field(db_session: Session, admin_user) -> None:
    set_user_email_identity(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        from_address="first@parish.org",
        reply_to="reply@parish.org",
    )
    db_session.commit()
    # A blank reply-to clears that field (replace-not-merge); from is updated.
    set_user_email_identity(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        from_address="second@parish.org",
        reply_to="  ",
    )
    db_session.commit()
    identity = get_user_email_identity(db_session, admin_user.id)
    assert identity.from_address == "second@parish.org"
    assert identity.reply_to is None


def test_malformed_from_address_is_rejected(db_session: Session, admin_user) -> None:
    with pytest.raises(EmailIdentityError, match="From address"):
        set_user_email_identity(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            from_address="not-an-email",
            reply_to=None,
        )


def test_malformed_reply_to_is_rejected(db_session: Session, admin_user) -> None:
    with pytest.raises(EmailIdentityError, match="Reply-to"):
        set_user_email_identity(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            from_address="ok@parish.org",
            reply_to="also-broken",
        )


def test_clear_removes_the_identity(db_session: Session, admin_user) -> None:
    set_user_email_identity(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        from_address="ansel@parish.example",
        reply_to=None,
    )
    db_session.commit()
    assert clear_user_email_identity(db_session, admin_user.id) is True
    db_session.commit()
    identity = get_user_email_identity(db_session, admin_user.id)
    assert identity.from_address is None
    # Clearing an already-absent identity is a no-op returning False.
    assert clear_user_email_identity(db_session, admin_user.id) is False


def test_personal_resend_secret_is_encrypted_and_ready(db_session: Session, admin_user) -> None:
    set_user_email_account(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        provider="resend",
        from_address="sender@example.org",
        reply_to="reply@example.org",
        gmail_account_id=None,
    )
    account = set_user_email_secret(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        key=RESEND_API_KEY,
        value="re_personal_secret",
    )
    db_session.commit()

    row = db_session.exec(
        select(UserEmailIdentity).where(UserEmailIdentity.user_id == admin_user.id)
    ).one()
    assert row.credentials_encrypted is not None
    assert "re_personal_secret" not in row.credentials_encrypted
    assert decrypt_credentials(row.credentials_encrypted)[RESEND_API_KEY] == "re_personal_secret"
    assert account.ready is True


def test_personal_resend_honors_an_explicit_from_address(
    db_session: Session, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_user_email_account(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        provider="resend",
        from_address="personal@example.org",
        reply_to=None,
        gmail_account_id=None,
    )
    set_user_email_secret(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        key=RESEND_API_KEY,
        value="re_personal_secret",
    )
    db_session.commit()
    calls = []

    def fake_send(**kwargs):
        calls.append(kwargs)
        return {"provider": "resend", "status_code": 200, "provider_message_id": "message"}

    monkeypatch.setattr(
        "backend.modules.communications.email_sender.send_resend_email",
        fake_send,
    )
    send_personal_email(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        from_address="operation@example.org",
        to="recipient@example.org",
        subject="Hello",
        text="Body",
    )

    assert calls[0]["from_address"] == "operation@example.org"


def test_personal_gmail_sends_through_the_users_gmail_login(
    session_factory, db_session: Session, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    google = fake_google(monkeypatch, "person@gmail.com", session_factory)
    login = gmail_login(db_session, admin_user)
    account = set_user_email_account(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        provider="gmail",
        from_address=None,
        reply_to="reply@example.org",
        gmail_account_id=login.id,
    )
    db_session.commit()
    # The From line is what Google reports for the login, never typed in.
    assert account.gmail_address == "person@gmail.com"
    assert account.ready is True

    result = send_personal_email(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        to="recipient@example.org",
        subject="Hello",
        text="Body",
    )

    assert result["provider"] == "gmail"
    assert result["provider_thread_id"] == "thread-1"
    assert google.sends[0]["headers"]["Authorization"] == "Bearer fresh-access-token"
    message = message_from_bytes(base64.urlsafe_b64decode(google.sends[0]["json"]["raw"]))
    assert message["To"] == "recipient@example.org"
    assert message["Reply-To"] == "reply@example.org"
    # The refreshed token lives on the login, not on the email account.
    db_session.refresh(login)
    assert decrypt_credentials(login.credentials_encrypted)["access_token"] == (
        "fresh-access-token"
    )
    row = db_session.exec(
        select(UserEmailIdentity).where(UserEmailIdentity.user_id == admin_user.id)
    ).one()
    assert row.credentials_encrypted is None


def test_keeping_the_chosen_gmail_login_does_not_ask_google_again(
    session_factory, db_session: Session, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    google = fake_google(monkeypatch, "person@gmail.com", session_factory)
    login = gmail_login(db_session, admin_user)
    for reply_to in ("first@example.org", "second@example.org"):
        set_user_email_account(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            provider="gmail",
            from_address=None,
            reply_to=reply_to,
            gmail_account_id=login.id,
        )
        db_session.commit()
    assert len(google.profile_reads) == 1


def test_gmail_provider_requires_a_login(db_session: Session, admin_user) -> None:
    with pytest.raises(EmailIdentityError, match="Choose the Gmail connection"):
        set_user_email_account(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            provider="gmail",
            from_address=None,
            reply_to=None,
            gmail_account_id=None,
        )


@pytest.mark.parametrize(
    ("kwargs", "problem"),
    [
        ({"allowed_actions": ("read",)}, "Allow sending"),
        ({"status": "expired"}, "reconnected"),
    ],
)
def test_a_login_that_cannot_send_is_refused_when_chosen(
    session_factory,
    db_session: Session,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
    kwargs: dict,
    problem: str,
) -> None:
    google = fake_google(monkeypatch, "person@gmail.com", session_factory)
    login = gmail_login(db_session, admin_user, **kwargs)
    with pytest.raises(EmailIdentityError, match=problem):
        set_user_email_account(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            provider="gmail",
            from_address=None,
            reply_to=None,
            gmail_account_id=login.id,
        )
    assert google.refreshes == []


@pytest.mark.parametrize("audience", ["personal", "projects", "tenant"])
def test_another_users_gmail_login_cannot_be_chosen(
    session_factory,
    db_session: Session,
    admin_user,
    normal_user,
    monkeypatch: pytest.MonkeyPatch,
    audience: str,
) -> None:
    google = fake_google(monkeypatch, "someone-else@gmail.com", session_factory)
    theirs = gmail_login(db_session, normal_user)
    # Shared with the tenant or a project, it is still someone else's mailbox.
    theirs.audience = audience
    db_session.add(theirs)
    db_session.commit()
    with pytest.raises(EmailIdentityError, match="your own Gmail"):
        set_user_email_account(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            provider="gmail",
            from_address=None,
            reply_to=None,
            gmail_account_id=theirs.id,
        )
    assert google.refreshes == []


def test_sending_rechecks_the_login_grant(
    session_factory, db_session: Session, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Turning sending off on the connection stops personal sends at once."""
    google = fake_google(monkeypatch, "person@gmail.com", session_factory)
    login = gmail_login(db_session, admin_user)
    set_user_email_account(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        provider="gmail",
        from_address=None,
        reply_to=None,
        gmail_account_id=login.id,
    )
    db_session.commit()
    login.allowed_actions = ["read"]
    db_session.add(login)
    db_session.commit()

    assert get_user_email_account(db_session, admin_user.id).ready is False
    with pytest.raises(EmailDeliveryError, match="Allow sending"):
        send_personal_email(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            to="recipient@example.org",
            subject="Hello",
            text="Body",
        )
    assert google.sends == []


def test_google_rejecting_the_token_marks_the_login_expired(
    session_factory, db_session: Session, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    google = fake_google(monkeypatch, "person@gmail.com", session_factory)
    login = gmail_login(db_session, admin_user)
    set_user_email_account(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        provider="gmail",
        from_address=None,
        reply_to=None,
        gmail_account_id=login.id,
    )
    db_session.commit()
    google.send_status = 401

    with pytest.raises(EmailDeliveryError, match="401"):
        send_personal_email(
            db_session,
            user_id=admin_user.id,
            tenant_id=admin_user.tenant_id,
            to="recipient@example.org",
            subject="Hello",
            text="Body",
        )
    db_session.refresh(login)
    assert login.status == "expired"


def test_deleting_the_login_leaves_the_account_not_ready(
    session_factory, db_session: Session, admin_user, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch, "person@gmail.com", session_factory)
    login = gmail_login(db_session, admin_user)
    set_user_email_account(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        provider="gmail",
        from_address=None,
        reply_to=None,
        gmail_account_id=login.id,
    )
    db_session.commit()
    db_session.delete(login)
    db_session.commit()
    db_session.expire_all()

    account = get_user_email_account(db_session, admin_user.id)
    assert account.gmail_account_id is None
    assert account.ready is False


def test_personal_account_lookup_enforces_tenant(db_session: Session, admin_user) -> None:
    set_user_email_account(
        db_session,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        provider="resend",
        from_address="sender@example.org",
        reply_to=None,
        gmail_account_id=None,
    )
    account = get_user_email_account(
        db_session,
        admin_user.id,
        tenant_id=uuid.uuid4(),
        enforce_tenant=True,
    )
    assert account.provider is None


@pytest.mark.parametrize("audience", ["personal", "projects", "tenant"])
def test_project_less_account_use_admits_only_the_owner(
    db_session: Session, admin_user, normal_user, audience: str
) -> None:
    """The connector grant check without a project is the owner's own use:
    sharing a login never lets someone else use it outside a project."""
    from fastapi import HTTPException

    from backend.core.connectors.security.accounts import require_account_scope

    login = gmail_login(db_session, admin_user)
    login.audience = audience
    login.background_enabled = True
    for actor, admitted in ((admin_user.id, True), (normal_user.id, False)):
        if admitted:
            require_account_scope(
                login,
                tenant_id=login.tenant_id,
                project_id=None,
                actor_id=actor,
                action="gmail.send",
            )
            continue
        with pytest.raises(HTTPException):
            require_account_scope(
                login,
                tenant_id=login.tenant_id,
                project_id=None,
                actor_id=actor,
                action="gmail.send",
            )
