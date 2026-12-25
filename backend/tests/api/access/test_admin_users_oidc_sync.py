"""Integration tests for the manual is_admin toggle guard when
LODGE_OIDC_ADMIN_GROUPS is configured (part of the SSO scoping
series).

When admin role is continuously synced from IdP groups, the manual
toggle on /admin/users for OIDC users is a footgun — the change would
be undone on the user's next sign-in. The PATCH endpoint rejects it
with 409. Local-auth users are unaffected and remain manually editable
so the seeded admin@lodge.local recovery anchor still works.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User

pytestmark = pytest.mark.integration


@pytest.fixture
def admin_groups_configured():
    """Turn on group sync for the duration of one test."""
    original = settings.oidc_admin_groups
    settings.oidc_admin_groups = ["lodge-admins"]
    try:
        yield
    finally:
        settings.oidc_admin_groups = original


def _make_user(db_session: Session, *, auth_provider: str, is_admin: bool) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"oidc-sync-probe-{uuid.uuid4()}@example.com",
        display_name="probe",
        auth_provider=auth_provider,
        is_active=True,
        is_admin=is_admin,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestManualToggleGuard:
    def test_oidc_user_admin_toggle_rejected_when_sync_active(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_groups_configured,
    ):
        user = _make_user(db_session, auth_provider="oidc", is_admin=False)
        res = admin_client.patch(f"/api/admin/users/{user.id}", json={"is_admin": True})
        assert res.status_code == 409, res.text
        assert "LODGE_OIDC_ADMIN_GROUPS" in res.json()["detail"]
        db_session.refresh(user)
        assert user.is_admin is False

    def test_oidc_user_other_fields_still_editable_when_sync_active(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_groups_configured,
    ):
        # Display name + is_active must still be changeable; only the
        # is_admin toggle is locked.
        user = _make_user(db_session, auth_provider="oidc", is_admin=False)
        res = admin_client.patch(f"/api/admin/users/{user.id}", json={"display_name": "renamed"})
        assert res.status_code == 200, res.text
        assert res.json()["display_name"] == "renamed"

    def test_local_user_admin_toggle_still_works_when_sync_active(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_groups_configured,
    ):
        # The seeded admin@lodge.local is local-auth — must remain
        # manually editable so it serves as the recovery anchor when
        # the IdP group mapping is wrong.
        user = _make_user(db_session, auth_provider="local", is_admin=False)
        res = admin_client.patch(f"/api/admin/users/{user.id}", json={"is_admin": True})
        assert res.status_code == 200, res.text
        assert res.json()["is_admin"] is True

    def test_oidc_user_admin_toggle_works_when_sync_disabled(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        # Empty oidc_admin_groups = legacy manual-toggle behavior; OIDC
        # users are editable like local users.
        original = settings.oidc_admin_groups
        settings.oidc_admin_groups = []
        try:
            user = _make_user(db_session, auth_provider="oidc", is_admin=False)
            res = admin_client.patch(f"/api/admin/users/{user.id}", json={"is_admin": True})
            assert res.status_code == 200, res.text
            assert res.json()["is_admin"] is True
        finally:
            settings.oidc_admin_groups = original

    def test_oidc_user_no_op_admin_change_does_not_trip_guard(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_groups_configured,
    ):
        # PATCH with is_admin matching current value should be a no-op,
        # not a 409 — the user isn't actually being changed.
        user = _make_user(db_session, auth_provider="oidc", is_admin=False)
        res = admin_client.patch(f"/api/admin/users/{user.id}", json={"is_admin": False})
        assert res.status_code == 200, res.text
