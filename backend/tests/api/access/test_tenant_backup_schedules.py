"""Tests for per-tenant backup schedule support.

GET/PUT /api/admin/backups/schedule with X-Tenant-Id header.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def _tenant_id(admin_client: TestClient) -> str:
    slug = f"backup-{uuid.uuid4().hex}"
    response = admin_client.post(
        "/api/admin/tenants",
        json={"name": slug, "slug": slug},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


class TestGlobalScheduleFallback:
    def test_returns_defaults_without_tenant_context(self, admin_client: TestClient) -> None:
        """No X-Tenant-Id → returns global defaults."""
        res = admin_client.get("/api/admin/backups/schedule")
        assert res.status_code == 200
        body = res.json()
        assert body["cron"] == "0 3 * * 0"
        assert body["retention_count"] == 7
        assert body["tenant_id"] is None

    def test_put_global_then_get_returns_global(self, admin_client: TestClient) -> None:
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "30 4 * * *", "retention_count": 5},
        )
        res = admin_client.get("/api/admin/backups/schedule")
        assert res.status_code == 200
        body = res.json()
        assert body["cron"] == "30 4 * * *"
        assert body["tenant_id"] is None


class TestPerTenantSchedule:
    def test_tenant_put_creates_separate_row(self, admin_client: TestClient) -> None:
        """PUT with X-Tenant-Id creates a per-tenant row, leaving global unchanged."""
        tenant_id = _tenant_id(admin_client)

        # Write global schedule first.
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * * *", "retention_count": 7},
        )

        # Write a tenant-specific schedule.
        res = admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 1 * * *", "retention_count": 14},
            headers={"X-Tenant-Id": tenant_id},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["cron"] == "0 1 * * *"
        assert body["retention_count"] == 14
        assert body["tenant_id"] == tenant_id

    def test_tenant_get_returns_tenant_row(self, admin_client: TestClient) -> None:
        """GET with X-Tenant-Id returns the per-tenant row."""
        tenant_id = _tenant_id(admin_client)
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": False, "cron": "0 2 * * *", "retention_count": 3},
            headers={"X-Tenant-Id": tenant_id},
        )
        res = admin_client.get(
            "/api/admin/backups/schedule",
            headers={"X-Tenant-Id": tenant_id},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["cron"] == "0 2 * * *"
        assert body["enabled"] is False
        assert body["tenant_id"] == tenant_id

    def test_tenant_get_falls_back_to_global_when_no_tenant_row(
        self, admin_client: TestClient
    ) -> None:
        """A tenant with no per-tenant row falls back to the global row."""
        # Write global.
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 5 * * *", "retention_count": 10},
        )
        unknown_tenant = _tenant_id(admin_client)
        res = admin_client.get(
            "/api/admin/backups/schedule",
            headers={"X-Tenant-Id": unknown_tenant},
        )
        assert res.status_code == 200
        body = res.json()
        # Falls back to global — tenant_id in response reflects the global (None).
        assert body["cron"] == "0 5 * * *"
        assert body["tenant_id"] is None

    def test_two_tenants_isolated_schedules(self, admin_client: TestClient) -> None:
        """Two different tenants each get their own schedule."""
        tenant_a = _tenant_id(admin_client)
        tenant_b = _tenant_id(admin_client)

        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 1 * * *", "retention_count": 2},
            headers={"X-Tenant-Id": tenant_a},
        )
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": False, "cron": "0 6 * * *", "retention_count": 30},
            headers={"X-Tenant-Id": tenant_b},
        )

        a = admin_client.get("/api/admin/backups/schedule", headers={"X-Tenant-Id": tenant_a})
        b = admin_client.get("/api/admin/backups/schedule", headers={"X-Tenant-Id": tenant_b})

        assert a.json()["cron"] == "0 1 * * *"
        assert b.json()["cron"] == "0 6 * * *"
        assert a.json()["tenant_id"] == tenant_a
        assert b.json()["tenant_id"] == tenant_b

    def test_second_put_updates_not_duplicates(self, admin_client: TestClient) -> None:
        """A second PUT for the same tenant updates the existing row."""
        tenant_id = _tenant_id(admin_client)
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * * *", "retention_count": 7},
            headers={"X-Tenant-Id": tenant_id},
        )
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": False, "cron": "0 8 * * *", "retention_count": 20},
            headers={"X-Tenant-Id": tenant_id},
        )
        res = admin_client.get(
            "/api/admin/backups/schedule",
            headers={"X-Tenant-Id": tenant_id},
        )
        body = res.json()
        assert body["cron"] == "0 8 * * *"
        assert body["enabled"] is False
        assert body["retention_count"] == 20
