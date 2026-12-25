"""Integration tests for admin tenant-quotas CRUD."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_tenant_quotas import router as admin_quotas_router
from backend.models.access.users import User
from backend.models.tenants.quotas import (
    QUOTA_PERIOD_DAILY,
    QUOTA_PERIOD_MONTHLY,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import (
    METRIC_API_CALLS,
    METRIC_COMPUTE_MS,
    record_usage,
)
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _make_app(authed_user: User) -> FastAPI:
    """Build a synthetic FastAPI app with the admin quotas router
    + a stubbed auth dep so endpoint tests don't need a JWT."""
    app = FastAPI()
    app.include_router(admin_quotas_router, prefix="/api")
    from backend.api.auth import require_admin

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[require_admin] = _stub_admin
    return app


def _bind_session(db_session) -> None:
    class _Wrap:
        def __enter__(self_inner):
            return db_session

        def __exit__(self_inner, *_args):
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_tenant(db_session, *, slug: str) -> Tenant:
    t = create_tenant(db_session, name=f"Tenant {slug}", slug=slug)
    db_session.commit()
    return t


class TestCreateQuota:
    def test_create_201(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 1000,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        )
        assert res.status_code == 201
        body = res.json()
        assert body["tenant_id"] == str(t.id)
        assert body["metric"] == METRIC_API_CALLS
        assert body["limit_value"] == 1000
        assert body["enabled"] is True

    def test_create_unknown_metric_422(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": "bogus",
                "limit_value": 100,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        )
        assert res.status_code == 422

    def test_create_unknown_period_422(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 100,
                "period": "weekly",
            },
        )
        assert res.status_code == 422

    def test_create_zero_limit_422(self, db_session, admin_user) -> None:
        # gt=0 enforced at the pydantic layer.
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 0,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        )
        assert res.status_code == 422

    def test_unknown_tenant_404_not_409(self, db_session, admin_user) -> None:
        # FK violation for a non-existent tenant must surface as
        # 404 (resource not found), NOT as a misleading 409
        # "already exists". Pre-validation in the endpoint catches
        # this before the DB-level FK fails.
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(uuid.uuid4()),  # never inserted
                "metric": METRIC_API_CALLS,
                "limit_value": 100,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        )
        assert res.status_code == 404
        assert "not found" in res.json()["detail"].lower()

    def test_duplicate_scope_409(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        body = {
            "tenant_id": str(t.id),
            "metric": METRIC_API_CALLS,
            "limit_value": 100,
            "period": QUOTA_PERIOD_MONTHLY,
        }
        # First create succeeds.
        assert client.post("/api/admin/tenant-quotas", json=body).status_code == 201
        # Second with same (tenant, metric, period) → 409.
        res = client.post("/api/admin/tenant-quotas", json=body)
        assert res.status_code == 409


class TestListAndGet:
    def test_list_returns_ordered_rows(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        a = _make_tenant(db_session, slug="alpha")
        b = _make_tenant(db_session, slug="beta")
        client = TestClient(_make_app(admin_user))
        client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(a.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 100,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        )
        client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(b.id),
                "metric": METRIC_COMPUTE_MS,
                "limit_value": 5000,
                "period": QUOTA_PERIOD_DAILY,
            },
        )
        res = client.get("/api/admin/tenant-quotas")
        assert res.status_code == 200
        rows = res.json()
        assert len(rows) == 2
        assert rows[0]["quota"]["id"]
        assert rows[0]["used"] == 0
        assert rows[0]["exceeded"] is False

    def test_list_can_filter_by_tenant(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        a = _make_tenant(db_session, slug="a")
        b = _make_tenant(db_session, slug="b")
        client = TestClient(_make_app(admin_user))
        client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(a.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 100,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        )
        client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(b.id),
                "metric": METRIC_COMPUTE_MS,
                "limit_value": 5000,
                "period": QUOTA_PERIOD_DAILY,
            },
        )
        res = client.get("/api/admin/tenant-quotas", params={"tenant_id": str(a.id)})
        assert res.status_code == 200
        rows = res.json()
        assert len(rows) == 1
        assert rows[0]["quota"]["tenant_id"] == str(a.id)

    def test_get_one_404_on_unknown(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/admin/tenant-quotas/{uuid.uuid4()}")
        assert res.status_code == 404


class TestUpdate:
    def test_patch_limit_value(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        created = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 100,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        ).json()

        res = client.patch(
            f"/api/admin/tenant-quotas/{created['id']}",
            json={"limit_value": 5000},
        )
        assert res.status_code == 200
        assert res.json()["limit_value"] == 5000

    def test_patch_disable(self, db_session, admin_user) -> None:
        # Pause-without-deleting flow.
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        created = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 100,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        ).json()
        res = client.patch(
            f"/api/admin/tenant-quotas/{created['id']}",
            json={"enabled": False},
        )
        assert res.status_code == 200
        assert res.json()["enabled"] is False
        # Limit_value preserved on the row even though disabled.
        assert res.json()["limit_value"] == 100


class TestDelete:
    def test_delete_204(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        created = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 100,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        ).json()
        res = client.delete(f"/api/admin/tenant-quotas/{created['id']}")
        assert res.status_code == 204
        # Re-fetch returns 404.
        assert client.get(f"/api/admin/tenant-quotas/{created['id']}").status_code == 404

    def test_delete_unknown_404(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.delete(f"/api/admin/tenant-quotas/{uuid.uuid4()}")
        assert res.status_code == 404


class TestStatus:
    def test_status_returns_used_and_exceeded(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, slug="acme")
        client = TestClient(_make_app(admin_user))
        created = client.post(
            "/api/admin/tenant-quotas",
            json={
                "tenant_id": str(t.id),
                "metric": METRIC_API_CALLS,
                "limit_value": 10,
                "period": QUOTA_PERIOD_MONTHLY,
            },
        ).json()
        # Record 7 api calls.
        for _ in range(7):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        res = client.get(f"/api/admin/tenant-quotas/{created['id']}/status")
        assert res.status_code == 200
        body = res.json()
        assert body["used"] == 7
        assert body["exceeded"] is False
        assert body["remaining"] == 3
        assert body["quota"]["id"] == created["id"]

    def test_status_unknown_404(self, db_session, admin_user) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/admin/tenant-quotas/{uuid.uuid4()}/status")
        assert res.status_code == 404
