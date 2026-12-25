"""A user's Gmail connector login and a fake Google for personal sends."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

import backend.core.connectors.oauth.account_tokens as account_tokens
import backend.modules.communications.gmail_login_sender as gmail_login_sender
import backend.modules.communications.gmail_sender as gmail_sender
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount


def gmail_login(
    session: Session,
    owner: User,
    *,
    allowed_actions: tuple[str, ...] = ("read", "gmail.send"),
    status: str = "active",
    display_name: str = "Gmail",
    tenant_id: uuid.UUID | None = None,
) -> ConnectorAccount:
    account = ConnectorAccount(
        tenant_id=tenant_id if tenant_id is not None else owner.tenant_id,
        owner_user_id=owner.id,
        connector_type="gmail",
        display_name=display_name,
        credentials_encrypted=encrypt_credentials({"refresh_token": "refresh-1"}),
        audience="personal",
        allowed_actions=list(allowed_actions),
        status=status,
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account


class FakeResponse:
    def __init__(self, status_code: int, body: dict[str, Any] | None) -> None:
        self.status_code = status_code
        self._body = body
        self.content = b"{}" if body is not None else b""
        self.text = ""

    def json(self) -> dict[str, Any]:
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeGoogle:
    """Records refreshes, profile reads and sends; answers like Google."""

    def __init__(self, mailbox: str) -> None:
        self.mailbox = mailbox
        self.refreshes: list[str] = []
        self.profile_reads: list[str] = []
        self.sends: list[dict[str, Any]] = []
        self.send_status = 200

    def refresh(self, _spec, refresh_token, **_kwargs) -> dict[str, Any]:
        self.refreshes.append(refresh_token)
        return {"access_token": "fresh-access-token", "expires_in": 3600}

    def get(self, url, *, headers, timeout) -> FakeResponse:
        self.profile_reads.append(headers["Authorization"])
        assert url.endswith("/users/me/profile")
        return FakeResponse(200, {"emailAddress": self.mailbox})

    def post(self, url, *, headers, json, timeout) -> FakeResponse:
        self.sends.append({"url": url, "headers": headers, "json": json})
        if self.send_status != 200:
            return FakeResponse(self.send_status, {"error": {"message": "rejected"}})
        return FakeResponse(200, {"id": "gmail-message-1", "threadId": "thread-1"})


def fake_google(monkeypatch: pytest.MonkeyPatch, mailbox: str, session_factory) -> FakeGoogle:
    """Stand in for Google, and run the login's locked token session inside
    the test's transaction so it sees (and rolls back with) the test rows."""
    google = FakeGoogle(mailbox)
    monkeypatch.setattr(gmail_login_sender, "get_session", session_factory)
    monkeypatch.setattr(account_tokens, "refresh_access_token", google.refresh)
    monkeypatch.setattr(gmail_sender.httpx, "get", google.get)
    monkeypatch.setattr(gmail_sender.httpx, "post", google.post)
    return google
