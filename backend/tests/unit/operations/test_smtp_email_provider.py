"""SMTP as an outbound email provider next to Resend and the Gmail API.

The SMTP path authenticates with a username + password (for gmail.com,
an App Password) instead of an OAuth client, so it covers:
- ``smtp_sender``: credential resolution from tenant secrets, the
  transport (STARTTLS vs SMTPS, MIME assembly, error mapping).
- the managed-pipeline email writeback's ``spec.provider == "smtp"``.
"""

from __future__ import annotations

import smtplib
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.communications.smtp_sender as smtp_sender
from backend.models.pipelines import ManagedPipelineWritebackEffect
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.communications.email_sender import EMAIL_PROVIDERS, EmailDeliveryError
from backend.modules.communications.smtp_sender import (
    SmtpSender,
    resolve_tenant_smtp_sender,
    send_smtp_email,
    smtp_sender_for_tenant,
)
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.writeback_delivery import email_spec, send_email


def _ensure_tenant(session: Session, project: Project) -> None:
    if session.get(Tenant, project.tenant_id) is None:
        session.add(Tenant(id=project.tenant_id, name="SMTP Test", slug="smtp-test"))
        session.commit()


def _set_smtp_secrets(
    session: Session,
    project: Project,
    *,
    username: str = "owner@gmail.com",
    password: str = "abcd efgh ijkl mnop",
    host: str | None = None,
    port: str | None = None,
    from_address: str | None = None,
) -> None:
    from backend.modules.tenants.secrets import set_secret

    _ensure_tenant(session, project)
    set_secret(session, tenant_id=project.tenant_id, key="smtp.username", value=username)
    set_secret(session, tenant_id=project.tenant_id, key="smtp.password", value=password)
    if host is not None:
        set_secret(session, tenant_id=project.tenant_id, key="smtp.host", value=host)
    if port is not None:
        set_secret(session, tenant_id=project.tenant_id, key="smtp.port", value=port)
    if from_address is not None:
        set_secret(
            session, tenant_id=project.tenant_id, key="smtp.from_address", value=from_address
        )
    session.commit()


class _FakeSMTP:
    """Records the STARTTLS handshake + login + send for assertions."""

    instances: list["_FakeSMTP"] = []

    def __init__(
        self, host: str, port: int, timeout: float | None = None, context: object = None
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.logged_in: tuple[str, str] | None = None
        self.started_tls = False
        self.sent_message: Any = None
        self.sent_to: Any = None
        _FakeSMTP.instances.append(self)

    def __enter__(self) -> "_FakeSMTP":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def ehlo(self) -> None:
        return None

    def starttls(self, context: object = None) -> None:
        self.started_tls = True

    def login(self, username: str, password: str) -> None:
        self.logged_in = (username, password)

    refused_on_send: dict[str, Any] = {}

    def send_message(self, message: Any, to_addrs: Any = None) -> dict:
        self.sent_message = message
        self.sent_to = to_addrs
        return dict(self.refused_on_send)


@pytest.fixture(autouse=True)
def _reset_fake_smtp() -> None:
    _FakeSMTP.instances = []


# --- credential resolution ---------------------------------------------------


def test_resolve_returns_none_without_secrets(db_session: Session, project: Project) -> None:
    assert resolve_tenant_smtp_sender(db_session, project.tenant_id) is None


def test_sender_for_tenant_requires_username_and_password(
    db_session: Session, project: Project
) -> None:
    _ensure_tenant(db_session, project)
    from backend.modules.tenants.secrets import set_secret

    set_secret(db_session, tenant_id=project.tenant_id, key="smtp.username", value="a@gmail.com")
    db_session.commit()
    with pytest.raises(EmailDeliveryError, match="smtp.password"):
        smtp_sender_for_tenant(db_session, project.tenant_id)


def test_sender_defaults_gmail_host_and_strips_app_password(
    db_session: Session, project: Project
) -> None:
    _set_smtp_secrets(db_session, project)
    sender = smtp_sender_for_tenant(db_session, project.tenant_id)
    assert sender.host == "smtp.gmail.com"
    assert sender.port == 587
    # App Password spaces stripped; from_address defaults to the username.
    assert sender.password == "abcdefghijklmnop"
    assert sender.from_address == "owner@gmail.com"


def test_sender_honours_overrides_and_rejects_bad_port(
    db_session: Session, project: Project
) -> None:
    _set_smtp_secrets(
        db_session,
        project,
        host="smtp.mailgun.org",
        port="465",
        from_address="alerts@owner.com",
    )
    sender = smtp_sender_for_tenant(db_session, project.tenant_id)
    assert (sender.host, sender.port, sender.from_address) == (
        "smtp.mailgun.org",
        465,
        "alerts@owner.com",
    )

    from backend.modules.tenants.secrets import set_secret

    set_secret(db_session, tenant_id=project.tenant_id, key="smtp.port", value="not-a-port")
    db_session.commit()
    with pytest.raises(EmailDeliveryError, match="integer port"):
        smtp_sender_for_tenant(db_session, project.tenant_id)


# --- transport ----------------------------------------------------------------


def _sender(**overrides: Any) -> SmtpSender:
    base = {
        "host": "smtp.gmail.com",
        "port": 587,
        "username": "owner@gmail.com",
        "password": "apppw",
        "from_address": "owner@gmail.com",
    }
    base.update(overrides)
    return SmtpSender(**base)


def test_send_starttls_login_and_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smtp_sender.smtplib, "SMTP", _FakeSMTP)
    result = send_smtp_email(
        sender=_sender(),
        to=["a@example.com", "b@example.com"],
        subject="Renewal nudge",
        text="Body text",
        html="<p>Body</p>",
    )
    assert result["provider"] == "smtp"
    assert result["status_code"] == 250
    assert result["provider_message_id"] and result["provider_message_id"].startswith("<")
    conn = _FakeSMTP.instances[0]
    assert conn.started_tls is True
    assert conn.logged_in == ("owner@gmail.com", "apppw")
    assert conn.sent_to == ["a@example.com", "b@example.com"]
    assert conn.sent_message["From"] == "owner@gmail.com"
    assert conn.sent_message["Subject"] == "Renewal nudge"
    assert conn.sent_message.get_content_type() == "multipart/alternative"


def test_send_uses_implicit_tls_on_465(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smtp_sender.smtplib, "SMTP_SSL", _FakeSMTP)
    # SMTP (STARTTLS) must NOT be used on 465; blow up if it is.
    monkeypatch.setattr(
        smtp_sender.smtplib,
        "SMTP",
        lambda *a, **k: pytest.fail("port 465 must use SMTP_SSL, not STARTTLS"),
    )
    send_smtp_email(sender=_sender(port=465), to="a@example.com", subject="s", text="t")
    conn = _FakeSMTP.instances[0]
    # SMTP_SSL path does not call starttls.
    assert conn.started_tls is False
    assert conn.logged_in == ("owner@gmail.com", "apppw")


def test_send_maps_auth_failure_to_app_password_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    class _AuthFailSMTP(_FakeSMTP):
        def login(self, username: str, password: str) -> None:
            raise smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")

    monkeypatch.setattr(smtp_sender.smtplib, "SMTP", _AuthFailSMTP)
    with pytest.raises(EmailDeliveryError, match="App Password"):
        send_smtp_email(sender=_sender(), to="a@example.com", subject="s", text="t")


def test_send_never_leaks_password_on_generic_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    class _BoomSMTP(_FakeSMTP):
        def send_message(self, message: Any, to_addrs: Any = None) -> dict:
            raise smtplib.SMTPException(f"boom with {self.timeout}")

    monkeypatch.setattr(smtp_sender.smtplib, "SMTP", _BoomSMTP)
    with pytest.raises(EmailDeliveryError) as excinfo:
        send_smtp_email(
            sender=_sender(password="s3cr3t-app-pw"),
            to="a@example.com",
            subject="s",
            text="t",
        )
    assert "s3cr3t-app-pw" not in str(excinfo.value)
    assert "SMTPException" in str(excinfo.value)


def test_send_fails_on_partial_recipient_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server accepts one recipient and refuses another — send_message
    returns (not raises) the refused map. That must surface as a failure,
    not a silent 250."""

    class _PartialRefuseSMTP(_FakeSMTP):
        refused_on_send = {"b@example.com": (550, b"No such user")}

    monkeypatch.setattr(smtp_sender.smtplib, "SMTP", _PartialRefuseSMTP)
    with pytest.raises(EmailDeliveryError, match="refused for b@example.com"):
        send_smtp_email(
            sender=_sender(),
            to=["a@example.com", "b@example.com"],
            subject="s",
            text="t",
        )


def test_send_rejects_missing_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smtp_sender.smtplib, "SMTP", _FakeSMTP)
    with pytest.raises(EmailDeliveryError, match="text or html"):
        send_smtp_email(sender=_sender(), to="a@example.com", subject="s")


# --- provider registry + writeback integration ------------------------------


def test_smtp_is_a_registered_provider() -> None:
    assert "smtp" in EMAIL_PROVIDERS


def _email_node(config: dict | None = None) -> ExecutionNode:
    return ExecutionNode(
        node_key="mail_out",
        node_type="notification",
        config={
            "destination": "email",
            "delivery_destination": "recipient@example.com",
            "subject": "Deliverable ready",
            "message_template": "Report attached.",
            **(config or {}),
        },
        dependencies=[],
        enabled=True,
    )


def test_email_spec_carries_smtp_provider(project: Project) -> None:
    spec = email_spec(_email_node({"provider": "smtp"}))
    assert spec["provider"] == "smtp"


def test_notification_node_validation_accepts_smtp_without_from_address(
    db_session: Session, project: Project
) -> None:
    """An email notification node with provider 'smtp' has no node-config
    from_address (it comes from the smtp.* tenant secret), so validation
    must not demand one the way it does for resend."""
    from backend.models.pipelines.schemas import ManagedPipelineNodeSpec
    from backend.modules.managed_pipelines.validation.refs import validate_node_config

    node = ManagedPipelineNodeSpec(
        node_key="mail_out",
        node_type="notification",
        config={
            "destination": "email",
            "delivery_destination": "recipient@example.com",
            "subject": "Deliverable ready",
            "message_template": "Report attached.",
            "provider": "smtp",
        },
        enabled=True,
    )
    # No raise = saveable. (resend without from_address still raises,
    # covered by the sibling gmail/resend suites.)
    validate_node_config(db_session, project, node)


def test_send_email_writeback_dispatches_to_smtp(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = ManagedPipelineWritebackEffect(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        run_node_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        effect_key="node:email",
        status="sending",
        target_kind="email",
        target_id=None,
        artifact_kind=None,
        artifact_id=None,
        payload={"email": email_spec(_email_node({"provider": "smtp"}))},
    )
    calls: list[dict[str, Any]] = []

    def _fake_smtp_send(session, **kwargs):
        calls.append(kwargs)
        return {"status_code": 250, "provider_message_id": "<abc@lodge>"}

    monkeypatch.setattr(
        "backend.modules.communications.smtp_sender.send_tenant_smtp_email",
        _fake_smtp_send,
    )

    send_email(db_session, effect=effect, now=datetime.now(timezone.utc))

    assert effect.status == "sent"
    assert effect.payload["email"]["provider_message_id"] == "<abc@lodge>"
    assert calls[0]["tenant_id"] == effect.tenant_id
    assert calls[0]["to"] == "recipient@example.com"
