"""Authenticated per-user email provider API."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.api.user.email_sender as email_sender_api
from backend.models.access.user_email_identity import UserEmailIdentity
from backend.tests.support.gmail_login import fake_google, gmail_login

_BASE = "/api/users/me/email-sender"


def test_user_configures_personal_resend_without_secret_echo(
    user_client: TestClient,
    db_session: Session,
    normal_user,
) -> None:
    response = user_client.put(
        _BASE,
        json={
            "provider": "resend",
            "from_address": "person@example.org",
            "reply_to": "reply@example.org",
            "gmail_account_id": None,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["ready"] is False

    response = user_client.put(
        f"{_BASE}/secrets/resend.api_key",
        json={"value": "re_personal_api_test"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["resend_api_key_configured"] is True
    assert response.json()["ready"] is True
    assert "re_personal_api_test" not in response.text

    row = db_session.exec(
        select(UserEmailIdentity).where(UserEmailIdentity.user_id == normal_user.id)
    ).one()
    assert row.credentials_encrypted is not None
    assert "re_personal_api_test" not in row.credentials_encrypted


def test_user_sends_from_their_gmail_connector_login(
    session_factory,
    user_client: TestClient,
    db_session: Session,
    normal_user,
    monkeypatch,
) -> None:
    google = fake_google(monkeypatch, "person@gmail.com", session_factory)
    reader = gmail_login(db_session, normal_user, allowed_actions=("read",), display_name="Inbox")
    sender = gmail_login(db_session, normal_user, display_name="Outreach")

    listed = user_client.get(f"{_BASE}/gmail-logins")
    assert listed.status_code == 200, listed.text
    by_id = {item["id"]: item for item in listed.json()["logins"]}
    assert by_id[str(reader.id)]["can_send"] is False
    assert by_id[str(sender.id)]["can_send"] is True

    refused = user_client.put(
        _BASE,
        json={"provider": "gmail", "reply_to": None, "gmail_account_id": str(reader.id)},
    )
    assert refused.status_code == 422
    assert "Allow sending" in refused.json()["detail"]

    chosen = user_client.put(
        _BASE,
        json={"provider": "gmail", "reply_to": None, "gmail_account_id": str(sender.id)},
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["gmail_address"] == "person@gmail.com"
    assert chosen.json()["gmail_account_id"] == str(sender.id)
    assert chosen.json()["ready"] is True
    assert "access_token" not in chosen.text and "refresh" not in chosen.text

    sent = user_client.post(f"{_BASE}/test-send", json={"to": "reader@example.test"})
    assert sent.status_code == 200, sent.text
    assert sent.json()["provider"] == "gmail"
    assert sent.json()["provider_message_id"] == "gmail-message-1"
    assert len(google.sends) == 1


def test_app_password_secret_is_gone(user_client: TestClient) -> None:
    response = user_client.put(
        f"{_BASE}/secrets/gmail.app_password",
        json={"value": "abcd efgh ijkl mnop"},
    )
    assert response.status_code == 400


def test_another_users_gmail_logins_are_not_listed(
    user_client: TestClient,
    db_session: Session,
    admin_user,
) -> None:
    gmail_login(db_session, admin_user)
    listed = user_client.get(f"{_BASE}/gmail-logins")
    assert listed.status_code == 200
    assert listed.json()["logins"] == []


def test_user_cannot_read_another_users_email_account(
    client: TestClient,
    normal_user,
    admin_user,
) -> None:
    from backend.core.auth.tokens import issue_token_pair

    user_headers = {"Authorization": f"Bearer {issue_token_pair(normal_user).access_token}"}
    admin_headers = {"Authorization": f"Bearer {issue_token_pair(admin_user).access_token}"}
    configured = client.put(
        _BASE,
        headers=user_headers,
        json={
            "provider": "resend",
            "from_address": "person@example.org",
            "reply_to": None,
            "gmail_account_id": None,
        },
    )
    assert configured.status_code == 200

    other = client.get(_BASE, headers=admin_headers)
    assert other.status_code == 200
    assert other.json()["provider"] is None
    assert other.json()["from_address"] is None


def test_personal_email_test_uses_authenticated_user_locale(
    user_client: TestClient,
    db_session: Session,
    normal_user,
    monkeypatch,
) -> None:
    normal_user.locale_preference = "zh-TW"
    db_session.add(normal_user)
    db_session.commit()
    sent: dict[str, object] = {}

    def fake_send_personal_email(*_args, **kwargs):
        sent.update(kwargs)
        return {"provider": "resend", "provider_message_id": "message-1"}

    monkeypatch.setattr(
        email_sender_api,
        "send_personal_email",
        fake_send_personal_email,
    )

    response = user_client.post(
        f"{_BASE}/test-send",
        json={"to": "reader@example.test"},
    )

    assert response.status_code == 200, response.text
    assert sent["subject"] == "Lodge 個人電子郵件測試"
    assert sent["text"] == "您的 Lodge 個人電子郵件服務商已正確設定。"


@pytest.mark.parametrize(
    "principal",
    [
        {"granted_scopes": ["read"]},
        {"principal_kind": "service_account"},
    ],
)
def test_scoped_tokens_cannot_list_or_use_gmail_logins(principal: dict) -> None:
    """A Gmail login sends as a person's mailbox: only that signed-in person
    may pick it or send a test through it, never a scoped token."""
    from backend.core.auth.base import AuthUser

    user = AuthUser(
        user_id=str(uuid.uuid4()), email="token@example.test", display_name="Token", **principal
    )
    with pytest.raises(HTTPException) as listed:
        email_sender_api.list_my_gmail_logins(user=user)
    assert listed.value.status_code == 403
    with pytest.raises(HTTPException) as chosen:
        email_sender_api._require_signed_in_user(user)
    assert chosen.value.status_code == 403
