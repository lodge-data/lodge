"""Visible session-management tests.

Covers the user-facing /auth/me/sessions endpoints and the admin
/admin/users/{id}/sessions endpoints, plus the wiring from login/
logout/refresh into the session-row lifecycle.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.auth.local import hash_password
from backend.core.auth.sessions import derive_device_label
from backend.models.access.sessions import AuthSession
from backend.models.access.users import User

pytestmark = pytest.mark.integration


_PASSWORD = "test-password-1234"


@pytest.fixture
def regular_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"sess-{uuid.uuid4().hex[:8]}@k07.test",
        display_name="Sess User",
        hashed_password=hash_password(_PASSWORD),
        is_active=True,
        is_admin=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _login(client: TestClient, user: User) -> None:
    """Drop any leftover Authorization header and POST /auth/login.
    The TestClient retains cookies across calls, so subsequent
    requests are authed via the session cookies."""
    client.headers.pop("Authorization", None)
    res = client.post(
        "/api/auth/login",
        json={"email": user.email, "password": _PASSWORD},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body.get("mfa_required") is False


class TestDeviceLabel:
    @pytest.mark.parametrize(
        "ua, expected",
        [
            (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15) Chrome/120",
                "Chrome on macOS",
            ),
            (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/118",
                "Edge on Windows",
            ),
            (
                "Mozilla/5.0 (X11; Linux x86_64) Firefox/119.0",
                "Firefox on Linux",
            ),
            ("curl/8.4.0", "curl"),
            (None, "Unknown device"),
            ("", "Unknown device"),
            ("WeirdBot/1.0", "Unknown device"),
        ],
    )
    def test_label_extraction(self, ua, expected) -> None:
        assert derive_device_label(ua) == expected


class TestLoginRecordsSession:
    def test_login_creates_session_row(
        self, client: TestClient, db_session: Session, regular_user: User
    ) -> None:
        _login(client, regular_user)
        rows = list(
            db_session.scalars(
                select(AuthSession).where(col(AuthSession.user_id) == regular_user.id)
            )
        )
        assert len(rows) == 1
        assert rows[0].auth_method == "password"
        assert rows[0].revoked_at is None


class TestListMySessions:
    def test_list_returns_active_sessions(
        self, client: TestClient, db_session: Session, regular_user: User
    ) -> None:
        _login(client, regular_user)
        res = client.get("/api/auth/me/sessions")
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 1
        # The calling session is marked current.
        assert body[0]["is_current"] is True
        assert body[0]["auth_method"] == "password"
        # Sensitive bits never echoed back.
        assert "refresh_token_hash" not in body[0]


class TestRevokeMySession:
    def test_revoke_specific_session(
        self, client: TestClient, db_session: Session, regular_user: User
    ) -> None:
        # Pre-seed a SECOND session row that's not the calling one.
        other = AuthSession(
            id=uuid.uuid4(),
            user_id=regular_user.id,
            refresh_token_hash="0" * 64,  # not the calling cookie
            device_label="Other Browser",
            ip_address="10.0.0.1",
            user_agent="other-ua",
            auth_method="password",
        )
        db_session.add(other)
        db_session.commit()

        _login(client, regular_user)
        res = client.delete(f"/api/auth/me/sessions/{other.id}")
        assert res.status_code == 204

        db_session.expire_all()
        refreshed = db_session.get(AuthSession, other.id)
        assert refreshed is not None
        assert refreshed.revoked_at is not None

        # The calling session is still listed.
        listing = client.get("/api/auth/me/sessions").json()
        assert all(s["id"] != str(other.id) for s in listing)

    def test_revoke_unknown_session_returns_404(
        self, client: TestClient, regular_user: User
    ) -> None:
        _login(client, regular_user)
        bogus = uuid.uuid4()
        res = client.delete(f"/api/auth/me/sessions/{bogus}")
        assert res.status_code == 404

    def test_cannot_revoke_other_users_session(
        self, client: TestClient, db_session: Session, regular_user: User
    ) -> None:
        other_user = User(
            id=uuid.uuid4(),
            email=f"other-{uuid.uuid4().hex[:8]}@k07.test",
            display_name="Other",
            hashed_password=hash_password(_PASSWORD),
            is_active=True,
        )
        db_session.add(other_user)
        db_session.commit()
        other_session = AuthSession(
            id=uuid.uuid4(),
            user_id=other_user.id,
            refresh_token_hash="1" * 64,
            device_label="Other",
            ip_address=None,
            user_agent=None,
            auth_method="password",
        )
        db_session.add(other_session)
        db_session.commit()

        _login(client, regular_user)
        res = client.delete(f"/api/auth/me/sessions/{other_session.id}")
        assert res.status_code == 404
        # Unchanged in DB.
        refreshed = db_session.get(AuthSession, other_session.id)
        assert refreshed is not None
        assert refreshed.revoked_at is None


class TestRevokeOthers:
    def test_revoke_others_keeps_current_session(
        self, client: TestClient, db_session: Session, regular_user: User
    ) -> None:
        # Pre-seed two extra sessions that aren't the calling one.
        for hash_seed in ("a" * 64, "b" * 64):
            db_session.add(
                AuthSession(
                    id=uuid.uuid4(),
                    user_id=regular_user.id,
                    refresh_token_hash=hash_seed,
                    device_label="Old",
                    ip_address="10.0.0.2",
                    user_agent="old",
                    auth_method="password",
                )
            )
        db_session.commit()

        _login(client, regular_user)
        # Now there are 3 active sessions for this user.
        active_before = db_session.scalars(
            select(AuthSession).where(
                col(AuthSession.user_id) == regular_user.id,
                col(AuthSession.revoked_at).is_(None),
            )
        ).all()
        assert len(list(active_before)) == 3

        res = client.post("/api/auth/me/sessions/revoke-others")
        assert res.status_code == 204
        db_session.expire_all()
        active_after = list(
            db_session.scalars(
                select(AuthSession).where(
                    col(AuthSession.user_id) == regular_user.id,
                    col(AuthSession.revoked_at).is_(None),
                )
            )
        )
        # Only the calling session remains active.
        assert len(active_after) == 1


class TestAdminEndpoints:
    def test_admin_lists_user_sessions(
        self,
        admin_client: TestClient,
        db_session: Session,
        regular_user: User,
    ) -> None:
        # Seed one session for the target.
        db_session.add(
            AuthSession(
                id=uuid.uuid4(),
                user_id=regular_user.id,
                refresh_token_hash="c" * 64,
                device_label="Target Device",
                ip_address="10.0.0.3",
                user_agent="ua",
                auth_method="password",
            )
        )
        db_session.commit()
        res = admin_client.get(f"/api/admin/users/{regular_user.id}/sessions")
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 1
        assert body[0]["device_label"] == "Target Device"

    def test_non_admin_cannot_call_admin_listing(self, user_client: TestClient) -> None:
        res = user_client.get(f"/api/admin/users/{uuid.uuid4()}/sessions")
        assert res.status_code in (401, 403)

    def test_admin_revokes_single_session(
        self,
        admin_client: TestClient,
        db_session: Session,
        regular_user: User,
    ) -> None:
        sess = AuthSession(
            id=uuid.uuid4(),
            user_id=regular_user.id,
            refresh_token_hash="d" * 64,
            device_label="Drop me",
            ip_address=None,
            user_agent=None,
            auth_method="password",
        )
        db_session.add(sess)
        db_session.commit()
        res = admin_client.delete(f"/api/admin/users/{regular_user.id}/sessions/{sess.id}")
        assert res.status_code == 204
        db_session.expire_all()
        refreshed = db_session.get(AuthSession, sess.id)
        assert refreshed is not None
        assert refreshed.revoked_at is not None

    def test_admin_force_logout_revokes_all(
        self,
        admin_client: TestClient,
        db_session: Session,
        regular_user: User,
    ) -> None:
        # Seed two sessions.
        for h in ("e" * 64, "f" * 64):
            db_session.add(
                AuthSession(
                    id=uuid.uuid4(),
                    user_id=regular_user.id,
                    refresh_token_hash=h,
                    device_label="X",
                    ip_address=None,
                    user_agent=None,
                    auth_method="password",
                )
            )
        db_session.commit()
        res = admin_client.delete(f"/api/admin/users/{regular_user.id}/sessions")
        assert res.status_code == 204
        db_session.expire_all()
        active = list(
            db_session.scalars(
                select(AuthSession).where(
                    col(AuthSession.user_id) == regular_user.id,
                    col(AuthSession.revoked_at).is_(None),
                )
            )
        )
        assert active == []

    def test_admin_revoke_session_not_owned_by_user_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        regular_user: User,
    ) -> None:
        other_user = User(
            id=uuid.uuid4(),
            email=f"o-{uuid.uuid4().hex[:8]}@k07.test",
            display_name="Other",
            hashed_password=hash_password(_PASSWORD),
            is_active=True,
        )
        db_session.add(other_user)
        db_session.commit()
        sess = AuthSession(
            id=uuid.uuid4(),
            user_id=other_user.id,
            refresh_token_hash="9" * 64,
            device_label="O",
            ip_address=None,
            user_agent=None,
            auth_method="password",
        )
        db_session.add(sess)
        db_session.commit()
        # Probe with regular_user.id (the wrong user_id).
        res = admin_client.delete(f"/api/admin/users/{regular_user.id}/sessions/{sess.id}")
        assert res.status_code == 404
        db_session.expire_all()
        refreshed = db_session.get(AuthSession, sess.id)
        assert refreshed is not None
        assert refreshed.revoked_at is None


class TestLogoutClosesSession:
    def test_logout_marks_row_revoked(
        self, client: TestClient, db_session: Session, regular_user: User
    ) -> None:
        _login(client, regular_user)
        res = client.post("/api/auth/logout")
        assert res.status_code == 204
        db_session.expire_all()
        rows = list(
            db_session.scalars(
                select(AuthSession).where(col(AuthSession.user_id) == regular_user.id)
            )
        )
        assert len(rows) == 1
        assert rows[0].revoked_at is not None
