"""Integration tests for /api/admin/retention-policies."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


class TestAdminCRUD:
    def test_create_happy_path(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/retention-policies",
            json={
                "asset_kind": "document",
                "archive_after_days": 30,
                "description": "archive stale docs",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["asset_kind"] == "document"
        assert body["archive_after_days"] == 30
        assert body["enabled"] is True

    def test_unknown_kind_rejected_422(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/retention-policies",
            json={
                "asset_kind": "not-a-kind",
                "archive_after_days": 30,
            },
        )
        assert res.status_code == 422

    def test_duplicate_kind_returns_409(self, admin_client: TestClient) -> None:
        admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "entity", "archive_after_days": 30},
        )
        res = admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "entity", "archive_after_days": 60},
        )
        assert res.status_code == 409

    def test_invalid_days_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "document", "archive_after_days": 0},
        )
        assert res.status_code == 422

    def test_list_returns_created(self, admin_client: TestClient) -> None:
        admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "document", "archive_after_days": 30},
        )
        res = admin_client.get("/api/admin/retention-policies")
        assert res.status_code == 200
        kinds = {r["asset_kind"] for r in res.json()}
        assert "document" in kinds

    def test_patch_updates_fields(self, admin_client: TestClient) -> None:
        created = admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "document", "archive_after_days": 30},
        ).json()
        res = admin_client.patch(
            f"/api/admin/retention-policies/{created['id']}",
            json={"archive_after_days": 90, "enabled": False},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["archive_after_days"] == 90
        assert body["enabled"] is False

    def test_patch_missing_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            f"/api/admin/retention-policies/{uuid.uuid4()}",
            json={"archive_after_days": 30},
        )
        assert res.status_code == 404

    def test_delete(self, admin_client: TestClient) -> None:
        created = admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "document", "archive_after_days": 30},
        ).json()
        res = admin_client.delete(f"/api/admin/retention-policies/{created['id']}")
        assert res.status_code == 204
        # Second delete → 404.
        res2 = admin_client.delete(f"/api/admin/retention-policies/{created['id']}")
        assert res2.status_code == 404

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/retention-policies")
        assert res.status_code in (401, 403)


class TestApplyNow:
    def test_disabled_policy_refuses_to_apply(self, admin_client: TestClient) -> None:
        created = admin_client.post(
            "/api/admin/retention-policies",
            json={
                "asset_kind": "document",
                "archive_after_days": 30,
                "enabled": False,
            },
        ).json()
        res = admin_client.post(f"/api/admin/retention-policies/{created['id']}/apply")
        assert res.status_code == 400
        assert "disabled" in res.json()["detail"]

    def test_missing_policy_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.post(f"/api/admin/retention-policies/{uuid.uuid4()}/apply")
        assert res.status_code == 404

    def test_apply_returns_report(self, admin_client: TestClient) -> None:
        created = admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "document", "archive_after_days": 30},
        ).json()
        res = admin_client.post(f"/api/admin/retention-policies/{created['id']}/apply")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["policy_id"] == created["id"]
        assert body["asset_kind"] == "document"
        assert body["archived_count"] == 0  # no old docs
        assert body["capped"] is False

    def test_apply_emits_audit_event(
        self,
        admin_client: TestClient,
        db_session,
    ) -> None:
        """Regression guard: operator-triggered apply must emit
        ``retention.apply.manual`` so a privileged user can't
        archive thousands of rows with no audit trail."""
        from sqlmodel import select

        from backend.models.audit.logs import AuditLog

        created = admin_client.post(
            "/api/admin/retention-policies",
            json={"asset_kind": "document", "archive_after_days": 30},
        ).json()
        admin_client.post(f"/api/admin/retention-policies/{created['id']}/apply")
        rows = list(
            db_session.scalars(
                select(AuditLog)
                .where(AuditLog.event_type == "retention.apply.manual")
                .where(AuditLog.target_id == created["id"])
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].details["asset_kind"] == "document"
        # Invariant — audit row is hash-chained.
        assert rows[0].row_hash is not None
        assert len(rows[0].row_hash) == 64
