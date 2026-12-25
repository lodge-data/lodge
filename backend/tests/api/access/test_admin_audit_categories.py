"""Integration tests for the audit log category filter. Pins the
category-to-event-types mapping so a later change can't quietly drop
an event type from the operator's view."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.admin.audit import AUDIT_CATEGORIES
from backend.core.ops.audit_log import record_event
from backend.models.audit.logs import AuditLog

pytestmark = pytest.mark.integration


def _seed_event(db_session: Session, *, event_type: str, actor_email: str = "probe@x.local"):
    """Seed via the canonical writer so prev_hash + row_hash are set."""
    record_event(
        session=db_session,
        event_type=event_type,
        actor_email=actor_email,
        details={},
    )
    stmt = (
        select(AuditLog)
        .where(
            AuditLog.event_type == event_type,
            AuditLog.actor_email == actor_email,
        )
        .order_by(AuditLog.created_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    )
    return db_session.exec(stmt).first()


class TestAuditCategoriesEndpoint:
    def test_returns_known_categories(self, admin_client: TestClient):
        res = admin_client.get("/api/admin/audit/categories")
        assert res.status_code == 200, res.text
        body = res.json()
        assert set(body.keys()) == set(AUDIT_CATEGORIES)
        # Each category must have a non-empty event_type list.
        for k, v in body.items():
            assert isinstance(v, list) and v, k


class TestCategoryFilter:
    def test_auth_failures_includes_login_and_oidc(
        self, admin_client: TestClient, db_session: Session
    ):
        # Three events: one in-category from each event_type, one
        # out-of-category that must NOT appear in the response.
        login_failure = _seed_event(db_session, event_type="login.failure")
        oidc_rejected = _seed_event(db_session, event_type="auth.oidc.rejected")
        unrelated = _seed_event(db_session, event_type="login.success")

        res = admin_client.get("/api/admin/audit?category=auth_failures&limit=500")
        assert res.status_code == 200, res.text
        ids = {e["id"] for e in res.json()["events"]}
        assert str(login_failure.id) in ids
        assert str(oidc_rejected.id) in ids
        assert str(unrelated.id) not in ids

    def test_auth_admin_includes_role_sync_and_revoke(
        self, admin_client: TestClient, db_session: Session
    ):
        role_sync = _seed_event(db_session, event_type="admin.user.role_sync")
        revoke = _seed_event(db_session, event_type="admin.user.revoke_sessions")
        res = admin_client.get("/api/admin/audit?category=auth_admin&limit=500")
        assert res.status_code == 200, res.text
        ids = {e["id"] for e in res.json()["events"]}
        assert str(role_sync.id) in ids
        assert str(revoke.id) in ids

    def test_unknown_category_rejected(
        self, admin_client: TestClient, db_session: Session
    ):
        _seed_event(db_session, event_type="login.success")
        res = admin_client.get("/api/admin/audit?category=does_not_exist&limit=500")
        assert res.status_code == 422, res.text
        assert "Unknown audit category" in res.json()["detail"]

    def test_event_type_overrides_category(self, admin_client: TestClient, db_session: Session):
        # When both are passed, event_type wins so a precise lookup
        # narrows past the broader category.
        login_failure = _seed_event(db_session, event_type="login.failure")
        oidc_rejected = _seed_event(db_session, event_type="auth.oidc.rejected")
        res = admin_client.get(
            "/api/admin/audit?category=auth_failures&event_type=login.failure&limit=500"
        )
        assert res.status_code == 200, res.text
        ids = {e["id"] for e in res.json()["events"]}
        assert str(login_failure.id) in ids
        assert str(oidc_rejected.id) not in ids

    def test_repeated_categories_union_event_sets(
        self, admin_client: TestClient, db_session: Session
    ):
        failure = _seed_event(db_session, event_type="login.failure")
        share = _seed_event(db_session, event_type="share.link.redeemed")
        unrelated = _seed_event(db_session, event_type="backup.create")

        res = admin_client.get(
            "/api/admin/audit",
            params=[
                ("categories", "auth_failures"),
                ("categories", "share_access"),
                ("limit", "500"),
            ],
        )
        assert res.status_code == 200, res.text
        ids = {e["id"] for e in res.json()["events"]}
        assert str(failure.id) in ids
        assert str(share.id) in ids
        assert str(unrelated.id) not in ids

    def test_repeated_event_types_and_outcomes(
        self, admin_client: TestClient, db_session: Session
    ):
        login_success = _seed_event(db_session, event_type="login.success")
        login_failure = _seed_event(db_session, event_type="login.failure")
        backup = _seed_event(db_session, event_type="backup.create")

        res = admin_client.get(
            "/api/admin/audit",
            params=[
                ("event_types", "login.success"),
                ("event_types", "login.failure"),
                ("outcomes", "success"),
                ("limit", "500"),
            ],
        )
        assert res.status_code == 200, res.text
        events = res.json()["events"]
        ids = {e["id"] for e in events}
        assert str(login_success.id) in ids
        assert str(login_failure.id) in ids
        assert str(backup.id) not in ids
        assert all(e["row_hash"] for e in events)
        assert all("user_agent" in e and "prev_hash" in e for e in events)


class TestCategoriesRegistry:
    """Pin the full category dict so a refactor that drops an event
    type from the operator's view trips a test rather than silently
    hiding events."""

    def test_auth_failures_set(self):
        assert set(AUDIT_CATEGORIES["auth_failures"]) == {
            "login.failure",
            "auth.oidc.rejected",
        }

    def test_auth_admin_set(self):
        assert set(AUDIT_CATEGORIES["auth_admin"]) == {
            "admin.user.create",
            "admin.user.update",
            "admin.user.delete",
            "admin.user.role_sync",
            "admin.user.revoke_sessions",
            "scim.user.create",
            "scim.user.upsert",
            "scim.user.patch",
            "scim.user.deactivate",
        }

    def test_auth_invitations_set(self):
        assert set(AUDIT_CATEGORIES["auth_invitations"]) == {
            "admin.invitation.create",
            "admin.invitation.delete",
        }

    def test_auth_sessions_set(self):
        assert set(AUDIT_CATEGORIES["auth_sessions"]) == {
            "login.success",
            "logout",
            "admin.user.revoke_sessions",
        }

    def test_asset_lifecycle_set(self):
        assert set(AUDIT_CATEGORIES["asset_lifecycle"]) == {
            "asset.archive",
            "asset.archived",
            "asset.restore",
            "asset.restored",
            "connector.data.purge",
            "connector.data.purge_dry_run",
            "connector.data.purge_rebuild",
        }

    def test_realtime_activity_set(self):
        assert set(AUDIT_CATEGORIES["realtime_activity"]) == {
            "realtime.connection.join",
            "realtime.connection.disconnect",
            "realtime.session.create",
            "realtime.document.checkpoint",
            "realtime.document.store",
            "realtime.document.store_failed",
            "admin.realtime.connections.cleanup_stale",
            "admin.realtime.collab_state.repair_empty_ydoc",
        }
