"""Priced allowances, reservation expiry, invoice rating, and allowance alerts."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlmodel import select

from backend.models.communications.notifications import Notification
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.models.usage.billing import TenantInvoice
from backend.models.usage.events import UsageEvent
from backend.modules.metering.admission import AdmissionRefused, reserve, settle
from backend.modules.metering.policy import ResourceAllowance

pytestmark = pytest.mark.integration

GIB = 1024**3
AUGUST = datetime(2026, 8, 1, tzinfo=timezone.utc)
SEPTEMBER = datetime(2026, 9, 1, tzinfo=timezone.utc)
SINCE = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _tenant(db_session, slug: str, settings: dict) -> Tenant:
    tenant = Tenant(name=slug, slug=slug, settings_json=settings)
    db_session.add(tenant)
    db_session.flush()
    return tenant


def _settled(db_session, tenant_id, metric, actual, started_at, payer="lodge"):
    db_session.add(
        UsageAdmission(
            tenant_id=tenant_id,
            operation_id=uuid.uuid4(),
            metric=metric,
            reserved=0,
            actual=actual,
            status="completed",
            payer=payer,
            started_at=started_at,
            settled_at=started_at,
        )
    )


def test_overage_price_is_only_allowed_on_monthly_or_capacity_allowances():
    with pytest.raises(ValidationError, match="overage price"):
        ResourceAllowance(metric="api_calls", limit=1, period="daily", overage_usd_per_unit=1)
    capacity = ResourceAllowance(metric="database_bytes", limit=1, overage_usd_per_unit=0.5)
    assert capacity.period == "total" and capacity.billed


def test_priced_allowances_admit_past_their_limit(db_session):
    from backend.modules.metering.resources import admit_resources

    tenant = _tenant(
        db_session,
        "priced-admission",
        {
            "resources": {
                "allowances": [
                    {"metric": "storage_operations", "limit": 0, "overage_usd_per_unit": 1.5},
                    {"metric": "api_calls", "limit": 0},
                    # No gauge sample exists: an unpriced cap would fail closed.
                    {"metric": "database_bytes", "limit": 0, "overage_usd_per_unit": 0.5},
                ]
            }
        },
    )
    rows = admit_resources(
        db_session,
        tenant_id=tenant.id,
        project_id=None,
        quantities={"storage_operations": 5},
        operation_id=uuid.uuid4(),
        kind="job",
    )
    assert [row.metric for row in rows] == ["storage_operations"]
    with pytest.raises(AdmissionRefused, match="api_calls"):
        admit_resources(
            db_session,
            tenant_id=tenant.id,
            project_id=None,
            quantities={"api_calls": 1},
            operation_id=uuid.uuid4(),
            kind="request",
        )


def test_billed_ai_keeps_lodge_paying_past_the_included_amount(db_session, monkeypatch):
    from backend.core.llm.config import AgentConfig
    from backend.models.pipelines.llm_models import LLMModel
    from backend.modules.metering import ai_funding

    tenant = _tenant(
        db_session,
        "billed-ai",
        {"ai_funding": {"included_monthly_usd": 0.1, "after_allowance": "bill"}},
    )
    db_session.add(
        LLMModel(
            provider="openai",
            model_id="billed-ai-model",
            display_name="Billed",
            enabled=True,
            input_price_per_1m=1,
            output_price_per_1m=2,
        )
    )
    db_session.flush()
    monkeypatch.setattr(
        ai_funding, "platform_credentials", lambda _: ("platform", "https://api.openai.com/v1")
    )
    agent = AgentConfig(api_key="unused", base_url=None, provider="openai", model="billed-ai-model")
    first = ai_funding.admit_ai_call(db_session, tenant_id=tenant.id, project_id=None, agent=agent)
    ai_funding.settle_ai_call(db_session, first, {"prompt_tokens": 500_000, "completion_tokens": 0})
    second = ai_funding.admit_ai_call(db_session, tenant_id=tenant.id, project_id=None, agent=agent)
    assert second.payer == "lodge" and second.agent.api_key == "platform"


def test_expiry_settles_only_reservations_that_cannot_still_run(db_session):
    from backend.modules.metering.expiry import settle_expired_reservations

    tenant_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    def reserved(metric, quantity, kind, age):
        row = reserve(
            db_session,
            tenant_id=tenant_id,
            metric=metric,
            quantity=quantity,
            limit=None,
            since=SINCE,
            operation_id=uuid.uuid4(),
            details={"kind": kind} if kind else None,
        )
        row.started_at = now - age
        db_session.add(row)
        return row

    request = reserved("api_calls", 1, "request", timedelta(hours=2))
    egress = reserved("egress_bytes", 0, "request", timedelta(hours=2))
    job = reserved("compute_ms", 1, "job", timedelta(hours=27))
    live_job = reserved("compute_ms", 1, "job", timedelta(hours=20))
    # Age cannot prove a worker stopped or establish its actual usage.
    serving = reserved("compute_ms", 1, "serving", timedelta(hours=27))
    live_serving = reserved("compute_ms", 1, "serving", timedelta(hours=20))
    # An unknown kind has no established execution ceiling.
    unlisted = reserved("compute_ms", 1, "a_new_kind", timedelta(hours=27))
    live_unlisted = reserved("compute_ms", 1, "a_new_kind", timedelta(hours=20))
    ai = reserved("ai_cost_microusd", 100_000, None, timedelta(days=30))
    db_session.flush()

    assert settle_expired_reservations(db_session, now=now) == 2
    rows = (request, egress, job, live_job, serving, live_serving, unlisted, live_unlisted, ai)
    for row in rows:
        db_session.refresh(row)
    assert (request.actual, request.status) == (1, "failed")
    assert request.details["settled_by"] == "expiry"
    assert egress.actual == 0
    assert all(
        row.actual is None
        for row in (job, live_job, serving, live_serving, unlisted, live_unlisted, ai)
    )
    assert settle_expired_reservations(db_session, now=now) == 0


def _billed_tenant(db_session, slug: str) -> Tenant:
    return _tenant(
        db_session,
        slug,
        {
            "billing": {"monthly_price_usd": 1500},
            "ai_funding": {"included_monthly_usd": 1, "after_allowance": "bill"},
            "resources": {
                "allowances": [
                    {"metric": "api_calls", "limit": 1_000, "overage_usd_per_unit": 0.10},
                    {"metric": "compute_ms", "limit": 3_600_000, "overage_usd_per_unit": 1.5},
                    {"metric": "storage_bytes", "limit": GIB, "overage_usd_per_unit": 0.06},
                    {"metric": "egress_bytes", "limit": GIB},
                ]
            },
        },
    )


def test_invoice_rates_the_month_from_settled_admissions_and_gauge_averages(db_session):
    from backend.modules.metering.invoices import finalize, invoice_csv, refresh_draft

    tenant = _billed_tenant(db_session, "invoice-rating")
    in_august = AUGUST + timedelta(days=3)
    _settled(db_session, tenant.id, "api_calls", 3_500, in_august)
    _settled(db_session, tenant.id, "api_calls", 10_000, AUGUST - timedelta(seconds=1))
    _settled(db_session, tenant.id, "compute_ms", 3 * 3_600_000, in_august)
    _settled(db_session, tenant.id, "egress_bytes", 5 * GIB, in_august)
    _settled(db_session, tenant.id, "ai_cost_microusd", 3_500_000, in_august)
    _settled(db_session, tenant.id, "ai_cost_microusd", 9_000_000, in_august, payer="customer")
    # 3 GiB carried into August for 15 days, then 1 GiB for 16: 61/31 GiB.
    for at, quantity in (
        (datetime(2026, 7, 20, tzinfo=timezone.utc), 3 * GIB),
        (datetime(2026, 8, 16, tzinfo=timezone.utc), GIB),
    ):
        db_session.add(
            UsageEvent(
                tenant_id=tenant.id, metric="storage_bytes", quantity=quantity, emitted_at=at
            )
        )
    pending = reserve(
        db_session,
        tenant_id=tenant.id,
        metric="api_calls",
        quantity=1,
        limit=None,
        since=SINCE,
        operation_id=uuid.uuid4(),
    )
    pending.started_at = in_august
    db_session.add(pending)
    db_session.flush()

    invoice = refresh_draft(db_session, tenant.id, AUGUST, now=SEPTEMBER + timedelta(days=1))
    by_metric = {line.get("metric", line["kind"]): line for line in invoice.lines}
    assert by_metric["subscription"]["amount_microusd"] == 1_500_000_000
    assert by_metric["api_calls"]["amount_microusd"] == 250_000
    assert by_metric["compute_ms"]["amount_microusd"] == 3_000_000
    assert by_metric["storage_bytes"]["amount_microusd"] == 60_000
    assert by_metric["storage_bytes"]["samples"] == 1
    assert by_metric["egress_bytes"]["amount_microusd"] == 0
    assert by_metric["ai_cost_microusd"]["overage_microusd"] == 2_500_000
    assert invoice.total_microusd == 1_505_810_000
    assert invoice.unsettled == [
        {"metric": "api_calls", "reason": "unsettled", "count": 1, "reserved": 1}
    ]
    with pytest.raises(ValueError, match="unsettled"):
        finalize(db_session, invoice.id, operator="ops@example.com")

    settle(db_session, admission_id=pending.id, tenant_id=tenant.id, actual=1)
    final = finalize(db_session, invoice.id, operator="ops@example.com")
    assert final.status == "finalized" and final.finalized_by == "ops@example.com"
    assert final.unsettled == []
    assert "total,,,,,,,1505.81" in invoice_csv(final)
    with pytest.raises(ValueError, match="finalized"):
        refresh_draft(db_session, tenant.id, AUGUST)


def test_open_month_cannot_be_drafted(db_session):
    from backend.modules.metering.invoices import refresh_draft

    tenant = _billed_tenant(db_session, "open-month")
    with pytest.raises(ValueError, match="not ended"):
        refresh_draft(db_session, tenant.id, AUGUST, now=AUGUST + timedelta(days=10))


def test_priced_capacity_without_samples_blocks_finalization(db_session):
    from backend.modules.metering.invoices import rate_month

    tenant = _billed_tenant(db_session, "no-samples")
    rated = rate_month(db_session, tenant, AUGUST, now=SEPTEMBER)
    assert {"metric": "storage_bytes", "reason": "no_samples"} in rated.unsettled


def test_closed_months_are_drafted_once_for_billable_tenants(db_session):
    from backend.modules.metering.invoices import draft_closed_months

    billable = _billed_tenant(db_session, "drafted")
    plain = _tenant(db_session, "not-billed", {"resources": {"allowances": []}})
    now = SEPTEMBER + timedelta(days=2)
    drafted = draft_closed_months(db_session, now=now)
    tenants = {invoice.tenant_id for invoice in drafted}
    assert billable.id in tenants and plain.id not in tenants
    assert all(invoice.period_start == AUGUST for invoice in drafted)
    assert billable.id not in {i.tenant_id for i in draft_closed_months(db_session, now=now)}
    assert (
        db_session.exec(select(TenantInvoice).where(TenantInvoice.tenant_id == billable.id))
        .one()
        .status
        == "draft"
    )


def test_allowance_alerts_fire_once_per_threshold(db_session, admin_user):
    from backend.modules.metering.alerts import send_allowance_alerts
    from backend.modules.metering.resources import admit_resources

    tenant = _tenant(
        db_session,
        "alerted",
        {"resources": {"allowances": [{"metric": "storage_operations", "limit": 100}]}},
    )

    def use(quantity):
        [row] = admit_resources(
            db_session,
            tenant_id=tenant.id,
            project_id=None,
            quantities={"storage_operations": quantity},
            operation_id=uuid.uuid4(),
            kind="operation",
        )
        settle(db_session, admission_id=row.id, tenant_id=tenant.id, actual=quantity)

    use(85)
    assert send_allowance_alerts(db_session) == 1
    assert send_allowance_alerts(db_session) == 0
    use(15)
    assert send_allowance_alerts(db_session) == 1
    notes = db_session.exec(
        select(Notification).where(
            Notification.user_id == admin_user.id, Notification.tenant_id == tenant.id
        )
    ).all()
    assert sorted(n.delivery for n in notes) == ["email", "email", "in_app", "in_app"]


def _invoice_client(db_session, user, *, is_admin=True):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.auth import require_admin
    from backend.core.auth.base import AuthUser
    from backend.core.db.session import set_session_factory
    from backend.enterprise.api.admin_invoices import router

    class _Bound:
        def __enter__(self):
            return db_session

        def __exit__(self, *_):
            return None

    set_session_factory(lambda: _Bound())
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[require_admin] = lambda: AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.email,
        is_admin=is_admin,
        principal_kind="user",
    )
    return TestClient(app)


def test_invoice_review_flow_over_http(db_session, admin_user):
    tenant = _billed_tenant(db_session, "invoice-http")
    _settled(db_session, tenant.id, "api_calls", 2_000, AUGUST + timedelta(days=1))
    db_session.add(
        UsageEvent(tenant_id=tenant.id, metric="storage_bytes", quantity=GIB, emitted_at=AUGUST)
    )
    db_session.commit()
    client = _invoice_client(db_session, admin_user)

    preview = client.get(
        "/api/admin/tenant-invoices/preview",
        params={"tenant_id": str(tenant.id), "period": "2026-08"},
    )
    assert preview.status_code == 200 and preview.json()["status"] == "preview"
    assert (
        client.get("/api/admin/tenant-invoices", params={"tenant_id": str(tenant.id)}).json() == []
    )

    this_month = datetime.now(timezone.utc).strftime("%Y-%m")
    refused = client.post(
        "/api/admin/tenant-invoices", json={"tenant_id": str(tenant.id), "period": this_month}
    )
    assert refused.status_code == 409

    draft = client.post(
        "/api/admin/tenant-invoices", json={"tenant_id": str(tenant.id), "period": "2026-08"}
    )
    assert draft.status_code == 200, draft.text
    body = draft.json()
    assert body["status"] == "draft" and body["total_microusd"] == 1_500_100_000

    final = client.post(f"/api/admin/tenant-invoices/{body['id']}/finalize")
    assert final.status_code == 200, final.text
    assert final.json()["status"] == "finalized"
    csv_body = client.get(f"/api/admin/tenant-invoices/{body['id']}", params={"format": "csv"})
    assert csv_body.headers["content-type"].startswith("text/csv")
    assert csv_body.text.splitlines()[-1] == "total,,,,,,,1500.1"


def test_invoice_routes_refuse_tenant_admins(db_session, normal_user):
    client = _invoice_client(db_session, normal_user, is_admin=False)
    assert (
        client.get(
            "/api/admin/tenant-invoices", params={"tenant_id": str(uuid.uuid4())}
        ).status_code
        == 403
    )


def test_a_priced_deployment_ceiling_still_refuses(db_session, monkeypatch):
    from backend.config import settings
    from backend.modules.metering.resources import admit_resources

    monkeypatch.setattr(
        settings,
        "deployment_resource_limits",
        {"allowances": [{"metric": "api_calls", "limit": 0, "overage_usd_per_unit": 1}]},
    )
    with pytest.raises(AdmissionRefused, match="api_calls"):
        admit_resources(
            db_session,
            tenant_id=None,
            project_id=None,
            quantities={"api_calls": 1},
            operation_id=uuid.uuid4(),
            kind="request",
        )
