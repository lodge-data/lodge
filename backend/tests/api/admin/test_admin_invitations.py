"""Integration tests for /api/admin/invitations CRUD + the OIDC
require-invitation gate."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.invitations import PendingUserInvitation
from backend.models.access.users import User

pytestmark = pytest.mark.integration


def _email() -> str:
    return f"invitee-{uuid.uuid4()}@example.com"


class TestCreateInvitation:
    def test_admin_can_create_invitation(self, admin_client: TestClient):
        email = _email()
        res = admin_client.post(
            "/api/admin/invitations",
            json={"email": email, "is_admin_on_first_login": True},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["email"] == email
        assert body["is_admin_on_first_login"] is True
        assert body["consumed_at"] is None

    def test_email_lowercased(self, admin_client: TestClient):
        email = _email()
        res = admin_client.post("/api/admin/invitations", json={"email": email.upper()})
        assert res.status_code == 201, res.text
        assert res.json()["email"] == email.lower()

    def test_invalid_email_rejected(self, admin_client: TestClient):
        res = admin_client.post("/api/admin/invitations", json={"email": "not-an-email"})
        assert res.status_code == 400, res.text

    def test_duplicate_pending_invitation_rejected(self, admin_client: TestClient):
        email = _email()
        admin_client.post("/api/admin/invitations", json={"email": email})
        res = admin_client.post("/api/admin/invitations", json={"email": email})
        assert res.status_code == 409, res.text

    def test_invitation_for_existing_user_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        u = User(
            id=uuid.uuid4(),
            email=_email(),
            display_name="probe",
            is_active=True,
            is_admin=False,
        )
        db_session.add(u)
        db_session.commit()
        res = admin_client.post("/api/admin/invitations", json={"email": u.email})
        assert res.status_code == 409, res.text

    def test_non_admin_blocked(self, user_client: TestClient):
        res = user_client.post("/api/admin/invitations", json={"email": _email()})
        assert res.status_code == 403, res.text


class TestListInvitations:
    def test_default_excludes_consumed(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        active_email = _email()
        admin_client.post("/api/admin/invitations", json={"email": active_email})

        consumed = PendingUserInvitation(
            id=uuid.uuid4(),
            email=_email(),
            invited_by_email="admin@lodge.local",
            consumed_at=datetime.now(timezone.utc),
        )
        db_session.add(consumed)
        db_session.commit()

        res = admin_client.get("/api/admin/invitations")
        assert res.status_code == 200, res.text
        emails = [i["email"] for i in res.json()["invitations"]]
        assert active_email in emails
        assert consumed.email not in emails

    def test_include_consumed_returns_history(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        consumed = PendingUserInvitation(
            id=uuid.uuid4(),
            email=_email(),
            invited_by_email="admin@lodge.local",
            consumed_at=datetime.now(timezone.utc),
        )
        db_session.add(consumed)
        db_session.commit()

        res = admin_client.get("/api/admin/invitations?include_consumed=true")
        assert res.status_code == 200, res.text
        emails = [i["email"] for i in res.json()["invitations"]]
        assert consumed.email in emails


class TestDeleteInvitation:
    def test_admin_can_revoke_pending(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        email = _email()
        created = admin_client.post("/api/admin/invitations", json={"email": email}).json()
        res = admin_client.delete(f"/api/admin/invitations/{created['id']}")
        assert res.status_code == 204, res.text

    def test_404_for_missing(self, admin_client: TestClient):
        res = admin_client.delete(f"/api/admin/invitations/{uuid.uuid4()}")
        assert res.status_code == 404, res.text


class TestFindActiveInvitation:
    """Pure-ish test of the lookup helper used by handle_callback."""

    def test_unconsumed_unexpired_returned(self, db_session: Session):
        from backend.enterprise.auth.oidc import _find_active_invitation

        email = _email()
        inv = PendingUserInvitation(
            id=uuid.uuid4(),
            email=email,
            invited_by_email="admin@lodge.local",
        )
        db_session.add(inv)
        db_session.commit()

        result = _find_active_invitation(db_session, email)
        assert result is not None
        assert result.id == inv.id

    def test_consumed_returns_none(self, db_session: Session):
        from backend.enterprise.auth.oidc import _find_active_invitation

        email = _email()
        inv = PendingUserInvitation(
            id=uuid.uuid4(),
            email=email,
            invited_by_email="admin@lodge.local",
            consumed_at=datetime.now(timezone.utc),
        )
        db_session.add(inv)
        db_session.commit()

        assert _find_active_invitation(db_session, email) is None

    def test_expired_returns_none(self, db_session: Session):
        from backend.enterprise.auth.oidc import _find_active_invitation

        email = _email()
        inv = PendingUserInvitation(
            id=uuid.uuid4(),
            email=email,
            invited_by_email="admin@lodge.local",
            expires_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        db_session.add(inv)
        db_session.commit()

        assert _find_active_invitation(db_session, email) is None

    def test_email_match_case_insensitive(self, db_session: Session):
        from backend.enterprise.auth.oidc import _find_active_invitation

        email = _email()
        inv = PendingUserInvitation(
            id=uuid.uuid4(),
            email=email.lower(),
            invited_by_email="admin@lodge.local",
        )
        db_session.add(inv)
        db_session.commit()

        result = _find_active_invitation(db_session, email.upper())
        assert result is not None


class TestRequireInvitationGate:
    """Pin the gate config flag and the new rejection-reason value.
    The full callback flow is exercised end-to-end via OIDC tests; this
    file pins the policy invariants."""

    @pytest.fixture
    def require_on(self):
        original = settings.oidc_require_invitation
        settings.oidc_require_invitation = True
        try:
            yield
        finally:
            settings.oidc_require_invitation = original

    def test_invitation_required_reason_value(self, require_on):
        from backend.enterprise.auth.oidc import OIDCRejectionReason

        assert OIDCRejectionReason.INVITATION_REQUIRED == "invitation_required"

    def test_gate_off_does_not_fire(self, monkeypatch):
        # When the flag is off, the existing _check_oidc_allowlists
        # function returns None for an otherwise-permissible userinfo.
        monkeypatch.setattr(settings, "oidc_require_invitation", False)
        monkeypatch.setattr(settings, "oidc_allowed_email_domains", [])
        monkeypatch.setattr(settings, "oidc_allowed_google_hd", [])
        monkeypatch.setattr(settings, "oidc_allowed_groups", [])
        monkeypatch.setattr(settings, "oidc_require_mfa", False)
        monkeypatch.setattr(settings, "oidc_required_amr_values", ["mfa", "otp", "hwk"])
        from backend.enterprise.auth.oidc import _check_oidc_allowlists

        result = _check_oidc_allowlists({"email": "alice@example.com"})
        assert result is None
