"""Integration tests for the cross-tenant billing reports
aggregator + admin endpoint."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.enterprise.api.admin_billing_reports import router as billing_router
from backend.enterprise.metering.billing_reports import (
    generate_billing_report,
    report_to_csv,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import (
    METRIC_API_CALLS,
    METRIC_COMPUTE_MS,
    METRIC_LLM_TOKENS_INPUT,
    METRIC_STORAGE_BYTES,
    record_usage,
)
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _make_tenant(session: Session, slug: str, name: str | None = None) -> Tenant:
    t = create_tenant(session, name=name or f"Tenant {slug}", slug=slug)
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
    app.include_router(billing_router, prefix="/api")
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
    def test_counter_metrics_summed_per_tenant(self, db_session: Session) -> None:
        a = _make_tenant(db_session, "alpha")
        b = _make_tenant(db_session, "beta")
        for _ in range(40):
            record_usage(
                db_session,
                tenant_id=a.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        for _ in range(15):
            record_usage(
                db_session,
                tenant_id=b.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        report = generate_billing_report(db_session)
        rows = report.rows
        api_a = next(r for r in rows if r.tenant_id == a.id and r.metric == METRIC_API_CALLS)
        api_b = next(r for r in rows if r.tenant_id == b.id and r.metric == METRIC_API_CALLS)
        assert api_a.value == 40
        assert api_b.value == 15
        # Kind reflects metric registry classification.
        assert api_a.kind == "counter"
        assert api_b.kind == "counter"

    def test_gauge_metrics_use_latest_within_window(self, db_session: Session) -> None:
        # GAUGE metrics report the most-recent sample per tenant
        # within the window; older samples in-window are not summed.
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=200,
            emitted_at=datetime.now(timezone.utc) - timedelta(days=2),
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=850,
            emitted_at=datetime.now(timezone.utc),
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        storage = next(r for r in report.rows if r.metric == METRIC_STORAGE_BYTES)
        assert storage.value == 850
        assert storage.kind == "gauge"

    def test_excludes_null_tenant_rows(self, db_session: Session) -> None:
        # Instance-default-bucket events (tenant_id=None) are NOT
        # billing-meaningful — they would otherwise appear as a
        # "ghost tenant" in the CSV.
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=None,
            metric=METRIC_API_CALLS,
            quantity=999,
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=10,
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        # Only the real tenant's row appears.
        assert len(report.rows) == 1
        assert report.rows[0].tenant_id == t.id
        assert report.rows[0].value == 10

    def test_excludes_events_outside_window(self, db_session: Session) -> None:
        t = _make_tenant(db_session, "acme")
        # 60-day-old usage, outside the default current-month window.
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=999,
            emitted_at=datetime.now(timezone.utc) - timedelta(days=60),
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        # No rows: old usage outside the default window.
        assert report.rows == []

    def test_explicit_window(self, db_session: Session) -> None:
        t = _make_tenant(db_session, "acme")
        # Two events 3 days apart.
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_COMPUTE_MS,
            quantity=100,
            emitted_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_COMPUTE_MS,
            quantity=200,
            emitted_at=datetime(2026, 3, 4, tzinfo=timezone.utc),
        )
        db_session.commit()
        # Window covering both events.
        report = generate_billing_report(
            db_session,
            since=datetime(2026, 3, 1, tzinfo=timezone.utc),
            until=datetime(2026, 3, 5, tzinfo=timezone.utc),
        )
        assert len(report.rows) == 1
        assert report.rows[0].value == 300
        # Window covering only the second event.
        report = generate_billing_report(
            db_session,
            since=datetime(2026, 3, 3, tzinfo=timezone.utc),
            until=datetime(2026, 3, 5, tzinfo=timezone.utc),
        )
        assert report.rows[0].value == 200

    def test_inverted_window_returns_empty(self, db_session: Session) -> None:
        # since >= until → empty result with logged warning. The
        # report dataclass still carries the (broken) window so
        # downstream tooling sees what was requested.
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=1,
        )
        db_session.commit()
        now = datetime.now(timezone.utc)
        report = generate_billing_report(
            db_session,
            since=now,
            until=now - timedelta(hours=1),
        )
        assert report.rows == []
        assert report.period_start == now
        assert report.period_end == now - timedelta(hours=1)

    def test_stable_ordering(self, db_session: Session) -> None:
        # Rows ordered (tenant_name, metric, tenant_id) so the
        # CSV reads top-to-bottom in a billing-friendly grouping.
        t_z = _make_tenant(db_session, "z-tenant", name="Zoo Co")
        t_a = _make_tenant(db_session, "a-tenant", name="Acme Co")
        for tenant in (t_z, t_a):
            record_usage(
                db_session,
                tenant_id=tenant.id,
                metric=METRIC_API_CALLS,
                quantity=5,
            )
            record_usage(
                db_session,
                tenant_id=tenant.id,
                metric=METRIC_COMPUTE_MS,
                quantity=10,
            )
        db_session.commit()
        report = generate_billing_report(db_session)
        # Acme rows first (alphabetical), Zoo rows second.
        assert report.rows[0].tenant_name == "Acme Co"
        assert report.rows[0].metric == METRIC_API_CALLS
        assert report.rows[1].tenant_name == "Acme Co"
        assert report.rows[1].metric == METRIC_COMPUTE_MS
        assert report.rows[2].tenant_name == "Zoo Co"

    def test_metric_isolation(self, db_session: Session) -> None:
        # Tenant has events in two metrics — both appear as
        # separate rows.
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=10,
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_LLM_TOKENS_INPUT,
            quantity=5000,
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        metrics_seen = {r.metric for r in report.rows}
        assert metrics_seen == {METRIC_API_CALLS, METRIC_LLM_TOKENS_INPUT}


class TestCsvSerializer:
    def test_csv_header_pinned(self, db_session: Session) -> None:
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=1,
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        body = report_to_csv(report)
        reader = csv.reader(io.StringIO(body))
        header = next(reader)
        assert header == [
            "tenant_id",
            "tenant_name",
            "tenant_slug",
            "metric",
            "kind",
            "value",
            "period_start",
            "period_end",
        ]

    def test_csv_row_carries_iso_timestamps(self, db_session: Session) -> None:
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=1,
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        body = report_to_csv(report)
        rows = list(csv.reader(io.StringIO(body)))
        assert len(rows) == 2  # header + one data row
        # period_start / period_end are ISO 8601 strings.
        assert rows[1][6].endswith("+00:00") or "T" in rows[1][6]
        assert rows[1][7].endswith("+00:00") or "T" in rows[1][7]

    def test_csv_neutralizes_formula_injection(self, db_session: Session) -> None:
        # A malicious or accidentally-prefixed tenant name like
        # ``=HYPERLINK(...)`` would otherwise execute as a
        # formula when an admin opens the CSV in Excel /
        # LibreOffice. Tab-prefix neutralization turns the cell
        # into plain text.
        t = create_tenant(
            db_session,
            name='=HYPERLINK("http://evil.test","click")',
            slug="acme",
        )
        db_session.commit()
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=1,
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        body = report_to_csv(report)
        # The dangerous cell starts with TAB, NOT with =.
        # csv.writer will quote it because it contains a quote
        # character; the content inside the quotes starts with
        # \t before the =.
        assert '"\t=HYPERLINK' in body or "\t=HYPERLINK" in body
        # Sanity: the original = is no longer at a cell boundary.
        # A naive grep for ',=' or '\n=' must NOT match.
        assert ",=HYPERLINK" not in body
        assert "\n=HYPERLINK" not in body

    def test_csv_empty_report_has_header_only(self, db_session: Session) -> None:
        # Distinguishes "report ran, no usage" from "report failed".
        report = generate_billing_report(db_session)
        body = report_to_csv(report)
        rows = list(csv.reader(io.StringIO(body)))
        assert len(rows) == 1  # header only
        assert rows[0][0] == "tenant_id"


class TestEndpoint:
    def test_json_response(self, db_session: Session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=33,
        )
        db_session.commit()
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/admin/billing-reports")
        assert res.status_code == 200
        body = res.json()
        assert body["row_count"] == 1
        assert body["rows"][0]["value"] == 33
        assert body["rows"][0]["tenant_id"] == str(t.id)

    def test_csv_response(self, db_session: Session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=12,
        )
        db_session.commit()
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/admin/billing-reports", params={"format": "csv"})
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/csv")
        # Filename in Content-Disposition includes the window.
        assert "filename=" in res.headers["content-disposition"]
        assert ".csv" in res.headers["content-disposition"]
        # Body parses as CSV.
        rows = list(csv.reader(io.StringIO(res.text)))
        assert len(rows) == 2  # header + one data row
        assert rows[0][0] == "tenant_id"
        assert int(rows[1][5]) == 12  # value column

    def test_inverted_window_422(self, db_session: Session, admin_user) -> None:
        # Endpoint rejects since>=until at the HTTP boundary so
        # a caller can distinguish "definitively invalid" from
        # "valid but empty".
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/admin/billing-reports",
            params={
                "since": "2026-03-05T00:00:00+00:00",
                "until": "2026-03-01T00:00:00+00:00",
            },
        )
        assert res.status_code == 422
        assert "since" in res.json()["detail"].lower()

    def test_unknown_format_422(self, db_session: Session, admin_user) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/admin/billing-reports", params={"format": "xml"})
        assert res.status_code == 422

    def test_explicit_window_endpoint(self, db_session: Session, admin_user) -> None:
        _bind_session(db_session)
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=7,
            emitted_at=datetime(2026, 1, 15, tzinfo=timezone.utc),
        )
        db_session.commit()
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/admin/billing-reports",
            params={
                "since": "2026-01-01T00:00:00+00:00",
                "until": "2026-02-01T00:00:00+00:00",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["row_count"] == 1
        assert body["rows"][0]["value"] == 7

    def test_empty_window_json(self, db_session: Session, admin_user) -> None:
        # No tenants, no usage — endpoint still returns a 200
        # with a window-shaped envelope.
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/admin/billing-reports")
        assert res.status_code == 200
        body = res.json()
        assert body["row_count"] == 0
        assert body["rows"] == []
        assert "period_start" in body
        assert "period_end" in body


class TestCrossTenantPrivacy:
    def test_csv_only_includes_real_tenants(self, db_session: Session) -> None:
        # Same as test_excludes_null_tenant_rows but at the CSV
        # boundary — guards against a future change that re-
        # injects NULL-tenant rows somewhere downstream.
        t = _make_tenant(db_session, "acme")
        record_usage(
            db_session,
            tenant_id=None,
            metric=METRIC_API_CALLS,
            quantity=999,
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=10,
        )
        db_session.commit()
        report = generate_billing_report(db_session)
        body = report_to_csv(report)
        # NULL-tenant 999 must not appear in any cell.
        assert "999" not in body
        # Real-tenant 10 does.
        assert ",10," in body or body.endswith(",10\r\n") or body.endswith(",10\n")
