"""Integration tests for per-project cost attribution."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_cost_attribution import router as cost_router
from backend.enterprise.metering.cost_attribution import (
    generate_project_cost_attribution,
)
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import (
    METRIC_API_CALLS,
    METRIC_COMPUTE_MS,
    METRIC_STORAGE_BYTES,
    record_usage,
)
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _make_tenant(session: Session, slug: str) -> Tenant:
    t = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return t


def _make_project(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    owner_id: uuid.UUID,
    name: str,
) -> Project:
    p = Project(
        name=name,
        description="",
        owner_id=owner_id,
        tenant_id=tenant_id,
    )
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(cost_router, prefix="/api")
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


class TestAggregator:
    def test_groups_counter_metrics_by_project(self, db_session: Session, admin_user: User) -> None:
        t = _make_tenant(db_session, "acme")
        p_a = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        p_b = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project B")
        for _ in range(30):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                project_id=p_a.id,
            )
        for _ in range(10):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                project_id=p_b.id,
            )
        db_session.commit()
        report = generate_project_cost_attribution(db_session, tenant_id=t.id)
        # Two rows: one per project.
        api_rows = [r for r in report.rows if r.metric == METRIC_API_CALLS]
        assert len(api_rows) == 2
        a_row = next(r for r in api_rows if r.project_id == p_a.id)
        b_row = next(r for r in api_rows if r.project_id == p_b.id)
        assert a_row.value == 30
        assert b_row.value == 10
        assert a_row.project_name == "Project A"
        assert b_row.project_name == "Project B"
        assert a_row.kind == "counter"

    def test_gauge_uses_latest_per_project(self, db_session: Session, admin_user: User) -> None:
        t = _make_tenant(db_session, "acme")
        p = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        # Two storage_bytes samples — latest wins.
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=200,
            project_id=p.id,
            emitted_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=850,
            project_id=p.id,
            emitted_at=datetime.now(timezone.utc),
        )
        db_session.commit()
        report = generate_project_cost_attribution(db_session, tenant_id=t.id)
        storage = next(r for r in report.rows if r.metric == METRIC_STORAGE_BYTES)
        assert storage.value == 850
        assert storage.kind == "gauge"

    def test_excludes_null_project_id_rows(self, db_session: Session, admin_user: User) -> None:
        # Tenant-scoped events without project context (system
        # telemetry, request middleware on non-project paths)
        # don't fit the per-project chargeback story.
        t = _make_tenant(db_session, "acme")
        p = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=999,
            project_id=None,
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=10,
            project_id=p.id,
        )
        db_session.commit()
        report = generate_project_cost_attribution(db_session, tenant_id=t.id)
        # Only the project-scoped row appears.
        assert len(report.rows) == 1
        assert report.rows[0].project_id == p.id
        assert report.rows[0].value == 10

    def test_cross_tenant_isolation(self, db_session: Session, admin_user: User) -> None:
        # Tenant A's cost report shows ONLY its own projects'
        # usage — other tenants' projects are excluded.
        a = _make_tenant(db_session, "alpha")
        b = _make_tenant(db_session, "beta")
        p_a = _make_project(db_session, tenant_id=a.id, owner_id=admin_user.id, name="A-proj")
        p_b = _make_project(db_session, tenant_id=b.id, owner_id=admin_user.id, name="B-proj")
        record_usage(
            db_session,
            tenant_id=a.id,
            metric=METRIC_API_CALLS,
            quantity=10,
            project_id=p_a.id,
        )
        record_usage(
            db_session,
            tenant_id=b.id,
            metric=METRIC_API_CALLS,
            quantity=999,
            project_id=p_b.id,
        )
        db_session.commit()
        report_a = generate_project_cost_attribution(db_session, tenant_id=a.id)
        # Only A's project appears, with A's project NAME (not B's).
        # Defense-in-depth: assertions on project_id + project_name
        # ensure the hydration step didn't pull a name from a
        # different tenant's row.
        assert len(report_a.rows) == 1
        assert report_a.rows[0].project_id == p_a.id
        assert report_a.rows[0].project_name == "A-proj"
        assert report_a.rows[0].value == 10
        # B's project_id and project_name MUST NOT appear anywhere.
        assert all(r.project_id != p_b.id for r in report_a.rows)
        assert all(r.project_name != "B-proj" for r in report_a.rows)

    def test_window_excludes_old_events(self, db_session: Session, admin_user: User) -> None:
        t = _make_tenant(db_session, "acme")
        p = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        # 60-day-old usage falls outside default current-month
        # window.
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=999,
            project_id=p.id,
            emitted_at=datetime.now(timezone.utc) - timedelta(days=60),
        )
        db_session.commit()
        report = generate_project_cost_attribution(db_session, tenant_id=t.id)
        assert report.rows == []

    def test_explicit_window(self, db_session: Session, admin_user: User) -> None:
        t = _make_tenant(db_session, "acme")
        p = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_COMPUTE_MS,
            quantity=100,
            project_id=p.id,
            emitted_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_COMPUTE_MS,
            quantity=200,
            project_id=p.id,
            emitted_at=datetime(2026, 3, 4, tzinfo=timezone.utc),
        )
        db_session.commit()
        report = generate_project_cost_attribution(
            db_session,
            tenant_id=t.id,
            since=datetime(2026, 3, 1, tzinfo=timezone.utc),
            until=datetime(2026, 3, 5, tzinfo=timezone.utc),
        )
        assert len(report.rows) == 1
        assert report.rows[0].value == 300

    def test_inverted_window_returns_empty(self, db_session: Session, admin_user: User) -> None:
        t = _make_tenant(db_session, "acme")
        p = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=1,
            project_id=p.id,
        )
        db_session.commit()
        now = datetime.now(timezone.utc)
        report = generate_project_cost_attribution(
            db_session,
            tenant_id=t.id,
            since=now,
            until=now - timedelta(hours=1),
        )
        # Inverted window → empty result, but window preserved
        # so callers can see what was requested.
        assert report.rows == []
        assert report.tenant_id == t.id

    def test_stable_ordering(self, db_session: Session, admin_user: User) -> None:
        t = _make_tenant(db_session, "acme")
        p_z = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Zebra")
        p_a = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Apple")
        for proj in (p_z, p_a):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                project_id=proj.id,
            )
        db_session.commit()
        report = generate_project_cost_attribution(db_session, tenant_id=t.id)
        # Apple sorts before Zebra alphabetically.
        assert report.rows[0].project_name == "Apple"
        assert report.rows[1].project_name == "Zebra"

    def test_project_delete_cascades_set_null(self, db_session: Session, admin_user: User) -> None:
        # The schema declares ``usage_events.project_id`` ON DELETE
        # SET NULL. When a project is deleted, its events have
        # the FK cleared — the aggregator's
        # ``project_id IS NOT NULL`` filter then drops them, so
        # deleted-project usage simply vanishes from
        # cost-attribution reports. Pin this contract: a later
        # change that switches to CASCADE or RESTRICT changes the
        # downstream report semantics + needs operator review.
        t = _make_tenant(db_session, "acme")
        p = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=42,
            project_id=p.id,
        )
        db_session.commit()
        report_before = generate_project_cost_attribution(db_session, tenant_id=t.id)
        assert len(report_before.rows) == 1
        # Delete the project — FK SET NULL fires.
        db_session.delete(p)
        db_session.commit()
        report_after = generate_project_cost_attribution(db_session, tenant_id=t.id)
        # Deleted-project events vanish from the per-project report
        # (NULL project_id rows are excluded). The tenant usage
        # dashboard would still show the tenant-level total.
        assert report_after.rows == []


class TestEndpoint:
    def test_endpoint_returns_payload(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        p = _make_project(db_session, tenant_id=t.id, owner_id=admin_user.id, name="Project A")
        for _ in range(7):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                project_id=p.id,
            )
        db_session.commit()
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/admin/cost-attribution/{t.id}")
        assert res.status_code == 200
        body = res.json()
        assert body["tenant_id"] == str(t.id)
        assert body["row_count"] == 1
        assert body["rows"][0]["project_id"] == str(p.id)
        assert body["rows"][0]["value"] == 7

    def test_endpoint_404_unknown_tenant(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(f"/api/admin/cost-attribution/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_endpoint_422_inverted_window(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        client = TestClient(_make_app(admin_user))
        res = client.get(
            f"/api/admin/cost-attribution/{t.id}",
            params={
                "since": "2026-03-05T00:00:00+00:00",
                "until": "2026-03-01T00:00:00+00:00",
            },
        )
        assert res.status_code == 422
        assert "since" in res.json()["detail"].lower()
