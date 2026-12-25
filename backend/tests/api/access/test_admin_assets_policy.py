"""Tests for the admin asset-registry endpoints."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.api.apps.admin_assets_helpers import *  # noqa: F403


class TestPolicy:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.patch(
            "/api/admin/assets/document.chunks/policy",
            json={"enabled": False},
        )
        assert res.status_code == 403

    def test_unknown_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            "/api/admin/assets/nonexistent.asset/policy",
            json={"enabled": False},
        )
        assert res.status_code == 404

    def test_admin_updates_policy_and_audits(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            "/api/admin/assets/document.chunks/policy",
            json={
                "enabled": True,
                "freshness_sla_minutes": 120,
                "downstream_policy": "manual",
            },
        )
        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["asset_key"] == "document.chunks"
        assert body["enabled"] is True
        assert body["freshness_sla_minutes"] == 120
        assert body["effective_freshness_sla_minutes"] == 120
        assert body["downstream_policy"] == "manual"
        assert body["effective_downstream_policy"] == "manual"

        listed = admin_client.get("/api/admin/assets")
        assert listed.status_code == 200
        chunks = next(a for a in listed.json()["assets"] if a["key"] == "document.chunks")
        assert chunks["policy"]["freshness_sla_minutes"] == 120
        assert chunks["policy"]["downstream_policy"] == "manual"

        from sqlmodel import col, select

        from backend.api.deps import get_session
        from backend.models.audit.logs import AuditLog

        with get_session() as session:
            audits = list(
                session.execute(
                    select(AuditLog)
                    .where(col(AuditLog.event_type) == "admin.asset.policy.update")
                    .where(col(AuditLog.target_id) == "document.chunks")
                )
                .scalars()
                .all()
            )
        assert len(audits) >= 1

    def test_policy_disable_nulls_effective_sla(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            "/api/admin/assets/document.chunks/policy",
            json={"enabled": False, "freshness_sla_minutes": 60},
        )
        assert res.status_code == 200, res.json()
        body = res.json()
        assert body["enabled"] is False
        assert body["freshness_sla_minutes"] == 60
        assert body["effective_freshness_sla_minutes"] is None

    def test_policy_minutes_validation(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            "/api/admin/assets/document.chunks/policy",
            json={"freshness_sla_minutes": 0},
        )
        assert res.status_code == 422

    def test_downstream_policy_validation(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            "/api/admin/assets/document.chunks/policy",
            json={"downstream_policy": "surprise"},
        )
        assert res.status_code == 422


# ---------------------------------------------------------------------
# /admin/assets/{key}/partitions
# ---------------------------------------------------------------------
