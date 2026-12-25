"""Integration tests for API key TTL / expiration."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.api_keys import _is_expired
from backend.api.api_keys import router as api_keys_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.modules.api_keys.service import (
    issue_api_key,
    verify_api_key,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_admin_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(api_keys_router, prefix="/api")
    from backend.api.auth import get_current_user, require_admin

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.display_name,
            is_admin=authed_user.is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    app.dependency_overrides[require_admin] = _stub_user
    return app


# ---------------------------------------------------------------------------
# _is_expired pure helper
# ---------------------------------------------------------------------------


class TestIsExpired:
    def test_null_never_expires(self) -> None:
        assert _is_expired(None, now=datetime.now(timezone.utc)) is False

    def test_past_is_expired(self) -> None:
        now = datetime.now(timezone.utc)
        assert _is_expired(now - timedelta(seconds=1), now=now) is True

    def test_future_is_not_expired(self) -> None:
        now = datetime.now(timezone.utc)
        assert _is_expired(now + timedelta(days=30), now=now) is False

    def test_naive_datetime_coerced_utc(self) -> None:
        # SQLite test paths sometimes return naive timestamps.
        # The comparison must still be safe.
        now = datetime.now(timezone.utc)
        # Construct a naive past timestamp matching the same wall
        # clock as ``now``. The helper coerces it as UTC and rejects.
        naive_past = (now - timedelta(seconds=10)).replace(tzinfo=None)
        assert _is_expired(naive_past, now=now) is True

    def test_boundary_now_is_expired(self) -> None:
        # ``<=`` semantics: an exact-now timestamp is expired.
        now = datetime.now(timezone.utc)
        assert _is_expired(now, now=now) is True


# ---------------------------------------------------------------------------
# Service: issue + verify with expires_at
# ---------------------------------------------------------------------------


class TestIssueWithExpiresAt:
    def test_issue_no_expiry_default(self, db_session: Session, admin_user: User) -> None:
        issued = issue_api_key(
            db_session,
            name="forever",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        assert row.expires_at is None

    def test_issue_with_expiry_persisted(self, db_session: Session, admin_user: User) -> None:
        future = datetime.now(timezone.utc) + timedelta(days=30)
        issued = issue_api_key(
            db_session,
            name="thirty-days",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=future,
        )
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        assert row.expires_at is not None
        # Coerce to aware UTC if the test backend (SQLite) returns
        # naive — production uses TIMESTAMPTZ which round-trips
        # aware. Within a couple of seconds of the requested cutoff.
        stored = row.expires_at
        if stored.tzinfo is None:
            stored = stored.replace(tzinfo=timezone.utc)
        diff = abs((stored - future).total_seconds())
        assert diff < 5

    def test_issue_past_expiry_rejected(self, db_session: Session, admin_user: User) -> None:
        past = datetime.now(timezone.utc) - timedelta(days=1)
        with pytest.raises(ValueError):
            issue_api_key(
                db_session,
                name="dead-on-arrival",
                user_id=admin_user.id,
                created_by=admin_user.id,
                expires_at=past,
            )

    def test_issue_naive_expiry_coerced_utc(self, db_session: Session, admin_user: User) -> None:
        # A naive future timestamp gets coerced to UTC, not
        # rejected. Caller (an admin UI) might pass naive without
        # realizing.
        future_naive = (datetime.now(timezone.utc) + timedelta(days=10)).replace(tzinfo=None)
        issued = issue_api_key(
            db_session,
            name="naive-fine",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=future_naive,
        )
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        assert row.expires_at is not None


class TestVerifyWithExpiry:
    def test_active_key_with_no_expiry_verifies(
        self, db_session: Session, admin_user: User
    ) -> None:
        issued = issue_api_key(
            db_session,
            name="forever",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        row = verify_api_key(db_session, issued.plaintext)
        assert row is not None
        assert row.id == issued.id

    def test_active_key_with_future_expiry_verifies(
        self, db_session: Session, admin_user: User
    ) -> None:
        issued = issue_api_key(
            db_session,
            name="future",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.commit()
        assert verify_api_key(db_session, issued.plaintext) is not None

    def test_expired_key_rejected(self, db_session: Session, admin_user: User) -> None:
        # Issue with a future expiry, then back-date the row to
        # simulate the key naturally aging out.
        issued = issue_api_key(
            db_session,
            name="will-expire",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(row)
        db_session.commit()
        assert verify_api_key(db_session, issued.plaintext) is None

    def test_revoked_keys_rejected_independent_of_expiry(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Revocation should still reject even when expires_at is
        # NULL (never-expires) or in the future.
        issued = issue_api_key(
            db_session,
            name="will-be-revoked",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(days=365),
        )
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        row.revoked_at = datetime.now(timezone.utc)
        db_session.add(row)
        db_session.commit()
        assert verify_api_key(db_session, issued.plaintext) is None

    def test_expiry_doesnt_leak_existence(self, db_session: Session, admin_user: User) -> None:
        # An expired key returns the same None as an unknown key —
        # response shapes are indistinguishable so the verify path
        # doesn't double as a presence oracle.
        issued = issue_api_key(
            db_session,
            name="x",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(row)
        db_session.commit()
        # Expired:
        assert verify_api_key(db_session, issued.plaintext) is None
        # Unknown (random plaintext):
        assert verify_api_key(db_session, "exk_" + "a" * 48) is None


# ---------------------------------------------------------------------------
# Endpoint: issuance + listing
# ---------------------------------------------------------------------------


class TestEndpointExpiry:
    def test_post_with_expires_in_days(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys",
            json={"name": "ttl-30", "expires_in_days": 30},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["expires_at"] is not None
        assert body["is_expired"] is False
        # Wall-clock cutoff is ~30 days from now.
        cutoff = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
        diff_days = (cutoff - datetime.now(timezone.utc)).total_seconds() / 86400
        assert 29 < diff_days < 31

    def test_post_without_expiry_persists_null(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys",
            json={"name": "forever"},
        )
        assert resp.status_code == 201
        assert resp.json()["expires_at"] is None
        assert resp.json()["is_expired"] is False

    def test_post_zero_expires_in_days_rejected(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Pydantic ``ge=1`` rejects zero before the service runs.
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys",
            json={"name": "x", "expires_in_days": 0},
        )
        assert resp.status_code == 422

    def test_post_overlong_expires_in_days_rejected(
        self, db_session: Session, admin_user: User
    ) -> None:
        # 3651 days > 10-year cap.
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys",
            json={"name": "x", "expires_in_days": 3651},
        )
        assert resp.status_code == 422

    def test_list_surfaces_expires_at_and_is_expired(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Mix: one never-expires, one expires future, one already-
        # expired (back-dated).
        forever = issue_api_key(
            db_session,
            name="forever",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        future = issue_api_key(
            db_session,
            name="future",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(days=10),
        )
        expired = issue_api_key(
            db_session,
            name="expired",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.commit()
        row = db_session.get(ApiKey, expired.id)
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(row)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.get("/api/api-keys")
        assert resp.status_code == 200
        rows_by_id = {r["id"]: r for r in resp.json()}
        assert rows_by_id[str(forever.id)]["expires_at"] is None
        assert rows_by_id[str(forever.id)]["is_expired"] is False
        assert rows_by_id[str(future.id)]["expires_at"] is not None
        assert rows_by_id[str(future.id)]["is_expired"] is False
        assert rows_by_id[str(expired.id)]["is_expired"] is True
