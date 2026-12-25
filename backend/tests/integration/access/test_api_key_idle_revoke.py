"""Integration tests for idle API key auto-revoke."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.api_keys import router as api_keys_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.modules.api_keys.service import (
    issue_api_key,
    revoke_idle_keys,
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


def _backdate(session: Session, key_id, *, last_used_at=None, created_at=None) -> None:
    """Edit a key row's timestamps to simulate an idle / fresh state.

    Production never back-dates; this is purely a test affordance
    so we can exercise the cutoff logic without sleeping in real
    time. The migration uses TIMESTAMPTZ so SQLite test paths may
    return naive — the service-side coercion handles both cases."""
    row = session.get(ApiKey, key_id)
    if last_used_at is not None:
        row.last_used_at = last_used_at
    if created_at is not None:
        row.created_at = created_at
    session.add(row)
    session.commit()


# ---------------------------------------------------------------------------
# Service: revoke_idle_keys
# ---------------------------------------------------------------------------


class TestRevokeIdleKeys:
    def test_idle_days_below_one_rejected(self, db_session: Session, admin_user: User) -> None:
        # Sentinel guard against a caller bug that would otherwise
        # nuke every active key on the next tick.
        with pytest.raises(ValueError):
            revoke_idle_keys(db_session, idle_days=0)
        with pytest.raises(ValueError):
            revoke_idle_keys(db_session, idle_days=-1)

    def test_recently_used_kept(self, db_session: Session, admin_user: User) -> None:
        issued = issue_api_key(
            db_session,
            name="active",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        # Key was used yesterday — well within a 90-day window.
        _backdate(
            db_session,
            issued.id,
            last_used_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        revoked = revoke_idle_keys(db_session, idle_days=90)
        assert revoked == []
        row = db_session.get(ApiKey, issued.id)
        assert row.revoked_at is None

    def test_idle_used_revoked(self, db_session: Session, admin_user: User) -> None:
        issued = issue_api_key(
            db_session,
            name="stale",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        # Last touched 100 days ago.
        _backdate(
            db_session,
            issued.id,
            last_used_at=datetime.now(timezone.utc) - timedelta(days=100),
        )
        revoked = revoke_idle_keys(db_session, idle_days=90)
        db_session.commit()
        assert [r.id for r in revoked] == [issued.id]
        row = db_session.get(ApiKey, issued.id)
        assert row.revoked_at is not None

    def test_never_used_idle_revoked_via_created_at(
        self, db_session: Session, admin_user: User
    ) -> None:
        # A key created N days ago that has NEVER been used is
        # idle from creation. COALESCE(last_used_at, created_at).
        issued = issue_api_key(
            db_session,
            name="never-used",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        # last_used_at stays NULL; back-date created_at instead.
        _backdate(
            db_session,
            issued.id,
            created_at=datetime.now(timezone.utc) - timedelta(days=200),
        )
        revoked = revoke_idle_keys(db_session, idle_days=90)
        db_session.commit()
        assert [r.id for r in revoked] == [issued.id]

    def test_never_used_fresh_kept(self, db_session: Session, admin_user: User) -> None:
        # A key created today and never used is NOT idle.
        issued = issue_api_key(
            db_session,
            name="brand-new",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        revoked = revoke_idle_keys(db_session, idle_days=90)
        assert revoked == []
        row = db_session.get(ApiKey, issued.id)
        assert row.revoked_at is None

    def test_already_revoked_skipped(self, db_session: Session, admin_user: User) -> None:
        # An already-revoked key whose effective-last-touch is also
        # idle MUST stay with its original revoked_at — the original
        # revocation timeline survives.
        issued = issue_api_key(
            db_session,
            name="pre-revoked",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        _backdate(
            db_session,
            issued.id,
            last_used_at=datetime.now(timezone.utc) - timedelta(days=200),
        )
        original_revoked_at = datetime.now(timezone.utc) - timedelta(days=10)
        row = db_session.get(ApiKey, issued.id)
        row.revoked_at = original_revoked_at
        db_session.add(row)
        db_session.commit()
        revoked = revoke_idle_keys(db_session, idle_days=90)
        assert revoked == []
        # Row's revoked_at unchanged (compare seconds-tolerant for
        # SQLite naive coercion).
        row = db_session.get(ApiKey, issued.id)
        assert row.revoked_at is not None
        stored = row.revoked_at
        if stored.tzinfo is None:
            stored = stored.replace(tzinfo=timezone.utc)
        assert abs((stored - original_revoked_at).total_seconds()) < 5

    def test_expired_via_ttl_skipped(self, db_session: Session, admin_user: User) -> None:
        # An idle key whose TTL already fired is skipped — the
        # expired-state encoding (expires_at) is more informative
        # than a fresh idle stamp.
        issued = issue_api_key(
            db_session,
            name="ttl-expired-and-idle",
            user_id=admin_user.id,
            created_by=admin_user.id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.commit()
        # Back-date last_used + flip expires_at to the past.
        row = db_session.get(ApiKey, issued.id)
        row.last_used_at = datetime.now(timezone.utc) - timedelta(days=200)
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(row)
        db_session.commit()
        revoked = revoke_idle_keys(db_session, idle_days=90)
        assert revoked == []
        row = db_session.get(ApiKey, issued.id)
        # revoked_at stays NULL — the TTL is the canonical "this key
        # is dead" signal, not a duplicate idle stamp.
        assert row.revoked_at is None

    def test_mixed_set_partitioned(self, db_session: Session, admin_user: User) -> None:
        # Three keys: idle / active / never-used-fresh. Only the
        # idle one gets revoked.
        idle = issue_api_key(
            db_session,
            name="idle",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        active = issue_api_key(
            db_session,
            name="active",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        fresh = issue_api_key(
            db_session,
            name="fresh",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        _backdate(
            db_session,
            idle.id,
            last_used_at=datetime.now(timezone.utc) - timedelta(days=120),
        )
        _backdate(
            db_session,
            active.id,
            last_used_at=datetime.now(timezone.utc) - timedelta(days=2),
        )
        # ``fresh`` has NULL last_used_at + recent created_at.
        revoked = revoke_idle_keys(db_session, idle_days=90)
        db_session.commit()
        revoked_ids = {r.id for r in revoked}
        assert revoked_ids == {idle.id}
        # Verify ``active`` and ``fresh`` are still alive.
        assert db_session.get(ApiKey, active.id).revoked_at is None
        assert db_session.get(ApiKey, fresh.id).revoked_at is None


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_post_revokes_idle(self, db_session: Session, admin_user: User) -> None:
        idle = issue_api_key(
            db_session,
            name="idle",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        active = issue_api_key(
            db_session,
            name="active",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        _backdate(
            db_session,
            idle.id,
            last_used_at=datetime.now(timezone.utc) - timedelta(days=120),
        )
        _backdate(
            db_session,
            active.id,
            last_used_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys/revoke-idle",
            json={"idle_days": 90},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["revoked_count"] == 1
        assert body["revoked_ids"] == [str(idle.id)]
        # Active key still alive.
        assert db_session.get(ApiKey, active.id).revoked_at is None

    def test_post_below_minimum_rejected(self, db_session: Session, admin_user: User) -> None:
        # Pydantic ``ge=7`` rejects 6 before the service runs.
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys/revoke-idle",
            json={"idle_days": 6},
        )
        assert resp.status_code == 422

    def test_post_above_maximum_rejected(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys/revoke-idle",
            json={"idle_days": 366},
        )
        assert resp.status_code == 422

    def test_post_empty_no_revocations(self, db_session: Session, admin_user: User) -> None:
        # No idle keys → 200 with revoked_count=0. Operators can
        # poll this safely from cron without needing to special-case
        # "no work to do."
        issue_api_key(
            db_session,
            name="active",
            user_id=admin_user.id,
            created_by=admin_user.id,
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_admin_app(admin_user))
        resp = client.post(
            "/api/api-keys/revoke-idle",
            json={"idle_days": 90},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["revoked_count"] == 0
        assert body["revoked_ids"] == []
