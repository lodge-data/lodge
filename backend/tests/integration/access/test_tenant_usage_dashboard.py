"""Integration tests for the per-tenant usage dashboard
aggregator + admin endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_tenant_usage_dashboard import (
    router as admin_dashboard_router,
)
from backend.enterprise.metering.dashboard import get_tenant_usage_snapshot
from backend.models.tenants.quotas import (
    QUOTA_PERIOD_DAILY,
    QUOTA_PERIOD_MONTHLY,
    TenantQuota,
)
from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import USAGE_METRIC_NAMES
from backend.modules.metering import (
    METRIC_ACTIVE_USERS,
    METRIC_API_CALLS,
    METRIC_COMPUTE_MS,
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
    METRIC_STORAGE_BYTES,
    record_usage,
)
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _make_tenant(session: Session, slug: str) -> Tenant:
    t = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return t


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user) -> FastAPI:
    app = FastAPI()
    app.include_router(admin_dashboard_router, prefix="/api")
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


class TestSnapshotShape:
    def test_returns_one_row_per_canonical_metric(self, db_session: Session) -> None:
        # Empty stream, no quotas — every canonical metric still
        # appears in the response with value=0.
        t = _make_tenant(db_session, "acme")
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        assert len(snap.metrics) == len(USAGE_METRIC_NAMES)
        # Every canonical metric is represented.
        emitted = {m.metric for m in snap.metrics}
        assert emitted == set(USAGE_METRIC_NAMES)
        # All values are 0 since nothing has been recorded.
        assert all(m.value == 0 for m in snap.metrics)
        # No quotas configured.
        assert all(m.quota is None for m in snap.metrics)

    def test_metrics_in_stable_order(self, db_session: Session) -> None:
        # Order matches USAGE_METRIC_NAMES so dashboards render
        # the column grid identically across reads.
        t = _make_tenant(db_session, "acme")
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        assert [m.metric for m in snap.metrics] == list(USAGE_METRIC_NAMES)

    def test_kind_classification_per_metric(self, db_session: Session) -> None:
        t = _make_tenant(db_session, "acme")
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        kinds = {m.metric: m.kind for m in snap.metrics}
        # GAUGE metrics:
        assert kinds[METRIC_STORAGE_BYTES] == "gauge"
        assert kinds[METRIC_ACTIVE_USERS] == "gauge"
        # COUNTER metrics:
        assert kinds[METRIC_API_CALLS] == "counter"
        assert kinds[METRIC_COMPUTE_MS] == "counter"
        assert kinds[METRIC_LLM_TOKENS_INPUT] == "counter"
        assert kinds[METRIC_LLM_TOKENS_OUTPUT] == "counter"


class TestCounterAggregation:
    def test_api_calls_sums_within_period(self, db_session: Session) -> None:
        t = _make_tenant(db_session, "acme")
        # Record api calls, all in current month.
        for _ in range(42):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        api = next(m for m in snap.metrics if m.metric == METRIC_API_CALLS)
        assert api.value == 42

    def test_old_events_excluded_from_monthly(self, db_session: Session) -> None:
        # Events 60 days old are outside the monthly window —
        # excluded from the counter aggregation.
        t = _make_tenant(db_session, "acme")
        old = datetime.now(timezone.utc) - timedelta(days=60)
        for _ in range(99):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                emitted_at=old,
            )
        # Plus 5 events in current month.
        for _ in range(5):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        api = next(m for m in snap.metrics if m.metric == METRIC_API_CALLS)
        # Only the 5 current-month events counted.
        assert api.value == 5


class TestGaugeRead:
    def test_storage_bytes_uses_latest_sample(self, db_session: Session) -> None:
        # GAUGE metric: latest sample wins regardless of period.
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=100,
            emitted_at=datetime.now(timezone.utc) - timedelta(hours=2),
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=500,
            emitted_at=datetime.now(timezone.utc),
        )
        db_session.commit()
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        storage = next(m for m in snap.metrics if m.metric == METRIC_STORAGE_BYTES)
        # Latest, not sum.
        assert storage.value == 500


class TestQuotaIntegration:
    def test_quota_status_attached_when_configured(self, db_session: Session) -> None:
        t = _make_tenant(db_session, "acme")
        q = TenantQuota(
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            limit_value=100,
            period=QUOTA_PERIOD_MONTHLY,
        )
        db_session.add(q)
        db_session.commit()
        for _ in range(75):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        api = next(m for m in snap.metrics if m.metric == METRIC_API_CALLS)
        assert api.quota is not None
        assert api.quota.limit == 100
        assert api.quota.used == 75
        assert api.quota.remaining == 25
        assert api.quota.exceeded is False

    def test_metrics_without_quota_carry_none(self, db_session: Session) -> None:
        # Configure quota only on api_calls — every other metric
        # row carries quota=None.
        t = _make_tenant(db_session, "acme")
        q = TenantQuota(
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            limit_value=100,
            period=QUOTA_PERIOD_MONTHLY,
        )
        db_session.add(q)
        db_session.commit()
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        for m in snap.metrics:
            if m.metric == METRIC_API_CALLS:
                assert m.quota is not None
            else:
                assert m.quota is None

    def test_quota_period_must_match_to_attach(self, db_session: Session) -> None:
        # The dashboard requests period=monthly. A quota
        # configured with period=daily must NOT attach to the
        # monthly snapshot (different scopes).
        t = _make_tenant(db_session, "acme")
        q = TenantQuota(
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            limit_value=100,
            period=QUOTA_PERIOD_DAILY,
        )
        db_session.add(q)
        db_session.commit()
        snap = get_tenant_usage_snapshot(
            db_session,
            tenant_id=t.id,
            period=QUOTA_PERIOD_MONTHLY,
        )
        api = next(m for m in snap.metrics if m.metric == METRIC_API_CALLS)
        # Quota was configured for daily period; the monthly
        # snapshot doesn't see it.
        assert api.quota is None


class TestCrossTenantIsolation:
    def test_tenant_a_does_not_see_tenant_b_usage(self, db_session: Session) -> None:
        a = _make_tenant(db_session, "alpha")
        b = _make_tenant(db_session, "beta")
        # Heavy usage on B.
        for _ in range(200):
            record_usage(
                db_session,
                tenant_id=b.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        snap_a = get_tenant_usage_snapshot(db_session, tenant_id=a.id)
        api = next(m for m in snap_a.metrics if m.metric == METRIC_API_CALLS)
        # A's dashboard sees zero — B's events are isolated.
        assert api.value == 0


class TestEndpoint:
    def test_endpoint_returns_full_dashboard(self, db_session: Session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        for _ in range(7):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/admin/tenant-usage/{t.id}")
        assert res.status_code == 200
        body = res.json()
        assert body["tenant_id"] == str(t.id)
        assert body["period"] == "monthly"
        assert "sampled_at" in body
        # All canonical metrics in the response.
        emitted_metrics = {m["metric"] for m in body["metrics"]}
        assert emitted_metrics == set(USAGE_METRIC_NAMES)
        api = next(m for m in body["metrics"] if m["metric"] == METRIC_API_CALLS)
        assert api["value"] == 7

    def test_endpoint_404_unknown_tenant(self, db_session: Session, admin_user) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/admin/tenant-usage/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_endpoint_422_unknown_period(self, db_session: Session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        client = TestClient(_make_app(admin_user))
        res = client.get(
            f"/api/admin/tenant-usage/{t.id}",
            params={"period": "weekly"},
        )
        assert res.status_code == 422
        assert "weekly" in res.json()["detail"]

    def test_endpoint_quota_serialized_when_configured(
        self, db_session: Session, admin_user
    ) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        q = TenantQuota(
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            limit_value=50,
            period=QUOTA_PERIOD_MONTHLY,
        )
        db_session.add(q)
        for _ in range(30):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/admin/tenant-usage/{t.id}")
        assert res.status_code == 200
        body = res.json()
        api = next(m for m in body["metrics"] if m["metric"] == METRIC_API_CALLS)
        assert api["quota"] is not None
        assert api["quota"]["limit"] == 50
        assert api["quota"]["used"] == 30
        assert api["quota"]["remaining"] == 20
        assert api["quota"]["exceeded"] is False


class TestUSAGE_METRIC_NAMES_drift_guard:
    def test_dashboard_iterates_every_canonical_metric(self, db_session: Session) -> None:
        # The aggregator's internal assertion is the production
        # safety net; this test pins it explicitly. If a later
        # change drops a metric from USAGE_METRIC_NAMES without
        # updating CANONICAL_METRICS, the assertion fires.
        t = _make_tenant(db_session, "acme")
        snap = get_tenant_usage_snapshot(db_session, tenant_id=t.id)
        from backend.modules.metering import CANONICAL_METRICS

        assert {m.metric for m in snap.metrics} == set(CANONICAL_METRICS)
