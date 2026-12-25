"""HTTP tests for the admin ``email/test-send`` verification endpoint.

The route lets an operator prove a tenant's Resend config delivers with
one click. It is system-admin gated (like the tenant-secrets routes it
sits beside), resolves the sender identity from the secrets store, and
surfaces every Resend / validation failure as an actionable 4xx rather
than a 500.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.communications.email_sender as email_sender
import backend.modules.tenants.secrets as tenant_secrets
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.tenants.secrets import set_secret
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _tenant(session: Session, *, slug: str = "acme") -> uuid.UUID:
    tenant = create_tenant(session, name="Acme Research", slug=slug)
    session.commit()
    return tenant.id


def _configure(
    session: Session, tenant_id: uuid.UUID, *, api_key: bool, from_address: bool
) -> None:
    if api_key:
        set_secret(session, tenant_id=tenant_id, key="resend.api_key", value="re_test_key")
    if from_address:
        set_secret(
            session,
            tenant_id=tenant_id,
            key="resend.from_address",
            value="outreach@acme.com",
        )
    session.commit()


class TestSendDelivers:
    def test_sends_via_send_tenant_email_and_returns_provider_id(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tenant_id = _tenant(db_session)
        set_secret(db_session, tenant_id=tenant_id, key="resend.reply_to", value="replies@acme.com")
        _configure(db_session, tenant_id, api_key=True, from_address=True)

        captured: dict[str, object] = {}

        def fake_send(session, **kwargs):  # type: ignore[no-untyped-def]
            captured.update(kwargs)
            return {
                "provider": "resend",
                "provider_message_id": "resend-msg-9",
                "status_code": 200,
                "to": [kwargs["to"]],
                "subject": kwargs["subject"],
            }

        monkeypatch.setattr(email_sender, "send_tenant_email", fake_send)

        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com"},
        )

        assert res.status_code == 200, res.text
        assert res.json() == {"delivered": True, "provider_message_id": "resend-msg-9"}
        # The endpoint resolved the sender identity from the secrets store and
        # passed the operator-supplied recipient through unchanged.
        assert captured["from_address"] == "outreach@acme.com"
        assert captured["reply_to"] == "replies@acme.com"
        assert captured["to"] == "operator@acme.com"
        assert captured["subject"] == "Lodge email delivery test"
        assert "Acme Research" in str(captured["text"])

    def test_response_carries_no_secret(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tenant_id = _tenant(db_session)
        _configure(db_session, tenant_id, api_key=True, from_address=True)
        monkeypatch.setattr(
            email_sender,
            "send_tenant_email",
            lambda *a, **k: {"provider": "resend", "provider_message_id": "id-1"},
        )

        body = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com"},
        ).json()

        assert set(body) == {"delivered", "provider_message_id"}
        assert (
            "re_test_key"
            not in admin_client.post(
                f"/api/admin/tenants/{tenant_id}/email/test-send",
                json={"to": "operator@acme.com"},
            ).text
        )


class TestSurfacesFailures:
    def test_email_delivery_error_is_422_with_provider_message(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tenant_id = _tenant(db_session)
        _configure(db_session, tenant_id, api_key=True, from_address=True)

        def boom(*a, **k):  # type: ignore[no-untyped-def]
            raise EmailDeliveryError(
                "email delivery failed with status 403: the domain is not verified"
            )

        monkeypatch.setattr(email_sender, "send_tenant_email", boom)

        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com"},
        )

        assert res.status_code == 422
        assert "domain is not verified" in res.json()["detail"]

    def test_missing_api_key_is_actionable_422_and_never_sends(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tenant_id = _tenant(db_session)
        # from_address set, api_key absent -> get_secret returns None for the key.
        _configure(db_session, tenant_id, api_key=False, from_address=True)

        called = {"sent": False}

        def fake_send(*a, **k):  # type: ignore[no-untyped-def]
            called["sent"] = True
            return {}

        monkeypatch.setattr(email_sender, "send_tenant_email", fake_send)

        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com"},
        )

        assert res.status_code == 422
        assert "API key is not configured" in res.json()["detail"]
        assert called["sent"] is False

    def test_missing_from_address_is_actionable_422_and_never_sends(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tenant_id = _tenant(db_session)
        _configure(db_session, tenant_id, api_key=True, from_address=False)

        called = {"sent": False}
        monkeypatch.setattr(
            email_sender,
            "send_tenant_email",
            lambda *a, **k: called.__setitem__("sent", True),
        )

        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com"},
        )

        assert res.status_code == 422
        assert "from address is not configured" in res.json()["detail"]
        assert called["sent"] is False

    def test_unconfigured_via_get_secret_none(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Even if every secret read returns None (mocked), the endpoint
        short-circuits to a clear 422 rather than a 500 from the send path."""
        tenant_id = _tenant(db_session)
        monkeypatch.setattr(tenant_secrets, "get_secret", lambda *a, **k: None)

        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com"},
        )

        assert res.status_code == 422
        assert "not configured" in res.json()["detail"]


class TestGate:
    def test_unknown_tenant_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            f"/api/admin/tenants/{uuid.uuid4()}/email/test-send",
            json={"to": "operator@acme.com"},
        )
        assert res.status_code == 404

    def test_non_system_admin_forbidden(self, user_client: TestClient, db_session: Session) -> None:
        tenant_id = _tenant(db_session)
        res = user_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com"},
        )
        assert res.status_code in (401, 403)


class TestSmtpProvider:
    def test_sends_via_smtp_when_provider_smtp(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tenant_id = _tenant(db_session)
        set_secret(db_session, tenant_id=tenant_id, key="smtp.username", value="owner@gmail.com")
        set_secret(db_session, tenant_id=tenant_id, key="smtp.password", value="apppw")
        db_session.commit()

        captured: dict[str, object] = {}

        def fake_smtp(session, **kwargs):  # type: ignore[no-untyped-def]
            captured.update(kwargs)
            return {"provider": "smtp", "provider_message_id": "<m@lodge>", "status_code": 250}

        import backend.modules.communications.smtp_sender as smtp_mod

        monkeypatch.setattr(smtp_mod, "send_tenant_smtp_email", fake_smtp)

        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com", "provider": "smtp"},
        )
        assert res.status_code == 200, res.text
        assert res.json() == {"delivered": True, "provider_message_id": "<m@lodge>"}
        assert captured["to"] == "operator@acme.com"
        assert captured["subject"] == "Lodge email delivery test"

    def test_smtp_missing_password_is_422(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        tenant_id = _tenant(db_session)
        set_secret(db_session, tenant_id=tenant_id, key="smtp.username", value="owner@gmail.com")
        db_session.commit()
        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com", "provider": "smtp"},
        )
        assert res.status_code == 422
        assert "password is not configured" in res.json()["detail"]

    def test_unknown_provider_is_422(self, admin_client: TestClient, db_session: Session) -> None:
        tenant_id = _tenant(db_session)
        res = admin_client.post(
            f"/api/admin/tenants/{tenant_id}/email/test-send",
            json={"to": "operator@acme.com", "provider": "carrier-pigeon"},
        )
        assert res.status_code == 422
        assert "resend" in res.json()["detail"] and "smtp" in res.json()["detail"]
