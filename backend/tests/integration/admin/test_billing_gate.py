"""The read-only gate (unpaid or at the spend cap) and the tenant's own billing routes."""

# The request-admission fixtures are imported, so test parameters shadow them by name.
# ruff: noqa: F811

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlmodel import Session, select

from backend.api.auth.dependencies import get_auth_provider, get_current_user
from backend.core.auth.base import AuthUser
from backend.core.middleware import resource_metering
from backend.core.middleware.tenant_context import TenantContextMiddleware
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.models.usage.billing import TenantInvoice
from backend.modules.metering import write_gate
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.presets import STARTER_PRESET
from backend.tests.integration.misc.test_request_admission_hot_path import (  # noqa: F401
    committed,
    member_id,
    redis_server,
)
from backend.tests.support.fake_stripe import install_fake_stripe

pytestmark = pytest.mark.integration

HOUR_MS = 3_600_000


def _set(engine, tenant_id: uuid.UUID, **fields) -> None:
    with Session(engine) as session:
        tenant = session.get(Tenant, tenant_id)
        for name, value in fields.items():
            setattr(tenant, name, value)
        session.add(tenant)
        session.commit()


def _gated_app(tenant_id: uuid.UUID) -> FastAPI:
    async def authenticate(_token):
        return AuthUser(
            user_id=str(member_id(tenant_id)),
            email="member@example.com",
            display_name="Member",
            tenant_id=tenant_id,
        )

    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    app.dependency_overrides[get_auth_provider] = lambda: SimpleNamespace(
        validate_access_token=authenticate
    )

    @app.get("/api/things")
    async def read(user=Depends(get_current_user)):
        return {"ok": True}

    @app.post("/api/things")
    async def write(user=Depends(get_current_user)):
        return {"ok": True}

    @app.post("/api/things/1/export")
    async def export(user=Depends(get_current_user)):
        return {"ok": True}

    @app.put("/api/billing/self/spend-cap")
    async def cap(user=Depends(get_current_user)):
        return {"ok": True}

    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers={"Authorization": "Bearer t"},
    )


async def test_restricted_tenant_reads_and_exports_but_cannot_write(
    engine,
    committed,
    redis_server,
):
    tenant_id = committed({"max_concurrent_requests": 5})
    _set(engine, tenant_id, billing_state="restricted")

    async with _client(_gated_app(tenant_id)) as client:
        read = await client.get("/api/things")
        write = await client.post("/api/things")
        export = await client.post("/api/things/1/export")
        billing = await client.put("/api/billing/self/spend-cap")

    assert read.status_code == 200 and export.status_code == 200
    assert billing.status_code == 200
    assert write.status_code == 402
    assert write.json()["detail"]["code"] == "billing_restricted"
    assert write.json()["detail"]["billing_url"] == "/admin/billing-usage"


async def test_spend_cap_reached_refuses_writes_until_raised(
    engine,
    committed,
    redis_server,
    monkeypatch,
):
    from backend.modules.metering import request_admission

    monkeypatch.setattr(request_admission, "POLICY_TTL_S", 0.0)
    tenant_id = committed({"max_concurrent_requests": 5})
    now = datetime.now(timezone.utc)
    _set(
        engine,
        tenant_id,
        spend_cap_usd=Decimal("10.00"),
        month_to_date_microusd=10_000_000,
        month_to_date_at=now,
    )

    async with _client(_gated_app(tenant_id)) as client:
        capped = await client.post("/api/things")
        _set(engine, tenant_id, spend_cap_usd=Decimal("50.00"))
        raised = await client.post("/api/things")

    assert capped.status_code == 402
    assert capped.json()["detail"]["code"] == "spend_cap_reached"
    assert raised.status_code == 200


async def test_last_months_total_does_not_hold_the_cap(
    engine,
    committed,
    redis_server,
):
    tenant_id = committed({"max_concurrent_requests": 5})
    _set(
        engine,
        tenant_id,
        spend_cap_usd=Decimal("10.00"),
        month_to_date_microusd=50_000_000,
        month_to_date_at=datetime.now(timezone.utc) - timedelta(days=40),
    )

    async with _client(_gated_app(tenant_id)) as client:
        response = await client.post("/api/things")

    assert response.status_code == 200


def test_worker_jobs_and_inference_are_refused_while_restricted(db_session):
    from backend.modules.metering.resources import admit_resources, worker_admission_refusal

    tenant = Tenant(
        name="restricted-jobs",
        slug=f"restricted-{uuid.uuid4().hex[:6]}",
        billing_state="restricted",
        settings_json={"resources": {}},
    )
    db_session.add(tenant)
    db_session.flush()

    for kind in ("job", "inference"):
        with pytest.raises(AdmissionRefused) as refused:
            admit_resources(
                db_session,
                tenant_id=tenant.id,
                project_id=None,
                quantities={"compute_ms": 1},
                operation_id=uuid.uuid4(),
                kind=kind,
            )
        assert refused.value.reason == "billing_restricted"
    refusal = worker_admission_refusal(
        db_session, tenant_id=tenant.id, quantities={"compute_ms": 1}, kind="job"
    )
    assert refusal is not None and refusal.reason == "billing_restricted"


def test_restricted_tenant_cannot_open_a_realtime_write_session(db_session):
    from fastapi import HTTPException

    tenant = Tenant(
        name="no-collab",
        slug=f"no-collab-{uuid.uuid4().hex[:6]}",
        billing_state="restricted",
    )
    db_session.add(tenant)
    db_session.flush()

    with pytest.raises(HTTPException) as refused:
        write_gate.ensure_tenant_writable(db_session, tenant.id)

    assert refused.value.status_code == 402
    write_gate.ensure_tenant_writable(db_session, None)


# The tenant's own billing routes.


@pytest.fixture
def self_serve(db_session):
    tenant = Tenant(
        name="Self serve",
        slug=f"self-serve-{uuid.uuid4().hex[:6]}",
        plan="starter",
        settings_json=STARTER_PRESET.tenant_settings(),
        spend_cap_usd=Decimal("100.00"),
    )
    db_session.add(tenant)
    db_session.flush()
    at = datetime.now(timezone.utc).replace(day=1, hour=1)
    db_session.add(
        UsageAdmission(
            tenant_id=tenant.id,
            operation_id=uuid.uuid4(),
            metric="compute_ms",
            reserved=0,
            actual=30 * HOUR_MS,
            status="completed",
            payer="lodge",
            started_at=at,
            settled_at=at,
        )
    )
    db_session.commit()
    return tenant


def _route_client(db_session, tenant: Tenant, *, writer: bool = True):
    from fastapi.testclient import TestClient

    from backend.api.billing import router
    from backend.core.db.session import set_session_factory

    class _Bound:
        def __enter__(self):
            return db_session

        def __exit__(self, *_):
            return None

    set_session_factory(lambda: _Bound())
    # A tenant administrator holds every tenant capability.
    user = AuthUser(
        user_id=str(uuid.uuid4()),
        email="owner@example.com",
        display_name="Owner",
        tenant_id=tenant.id,
        is_admin=writer,
        principal_kind="user",
    )
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def test_billing_summary_shows_usage_estimate_and_cap(db_session, self_serve):
    client = _route_client(db_session, self_serve)

    body = client.get("/api/billing/self").json()

    compute = next(line for line in body["usage"] if line["metric"] == "compute_ms")
    assert compute["used_units"] == pytest.approx(30.0)
    assert compute["amount_microusd"] == 3_000_000
    assert body["month_to_date_microusd"] == 3_000_000
    assert body["estimated_total_microusd"] >= body["month_to_date_microusd"]
    assert Decimal(body["spend_cap_usd"]) == Decimal("100.00")
    assert body["billing_state"] == "active" and body["write_block"] is None


def test_lowering_the_cap_below_month_to_date_blocks_and_raising_it_lifts(db_session, self_serve):
    client = _route_client(db_session, self_serve)

    lowered = client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": "2.00"})
    assert lowered.status_code == 200, lowered.text
    assert lowered.json()["write_block"] == "spend_cap_reached"

    raised = client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": "25.50"})
    assert raised.json()["write_block"] is None
    removed = client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": None})
    assert removed.json()["spend_cap_usd"] is None

    assert (
        client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": "-1"}).status_code == 422
    )
    assert (
        client.put("/api/billing/self/spend-cap", json={"spend_cap_usd": "1.234"}).status_code
        == 422
    )


def test_status_route_reports_the_grace_deadline(db_session, self_serve):
    changed = datetime(2026, 11, 2, tzinfo=timezone.utc)
    self_serve.billing_state = "past_due"
    self_serve.billing_state_changed_at = changed
    db_session.commit()
    client = _route_client(db_session, self_serve, writer=False)

    body = client.get("/api/billing/self/status").json()

    assert body["billing_state"] == "past_due" and body["write_block"] is None
    assert datetime.fromisoformat(body["grace_ends_at"]) == changed + timedelta(days=7)


def test_invoice_list_shows_only_finalized_months_newest_first(db_session, self_serve):
    for month, status in ((8, "finalized"), (9, "finalized"), (10, "draft")):
        db_session.add(
            TenantInvoice(
                tenant_id=self_serve.id,
                period_start=datetime(2026, month, 1, tzinfo=timezone.utc),
                period_end=datetime(2026, month + 1, 1, tzinfo=timezone.utc),
                status=status,
                lines=[],
                unsettled=[],
                total_microusd=month,
                hosted_invoice_url=f"https://invoice.stripe.test/{month}",
                payment_status="paid",
            )
        )
    db_session.commit()
    client = _route_client(db_session, self_serve)

    invoices = client.get("/api/billing/self/invoices").json()

    assert [row["total_microusd"] for row in invoices] == [9, 8]
    assert invoices[0]["hosted_invoice_url"] == "https://invoice.stripe.test/9"


def test_portal_needs_stripe_and_a_customer(db_session, self_serve, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "frontend_url", "https://app.lodge.test")
    client = _route_client(db_session, self_serve)

    assert client.post("/api/billing/self/portal").status_code == 409  # no customer yet

    fake = install_fake_stripe(monkeypatch)
    self_serve.stripe_customer_id = fake.add_customer()
    db_session.commit()
    response = client.post("/api/billing/self/portal")

    assert response.status_code == 200
    assert response.json()["url"] == f"https://billing.stripe.test/{self_serve.stripe_customer_id}"


def test_portal_is_unavailable_without_stripe_keys(db_session, self_serve, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "frontend_url", "https://app.lodge.test")
    monkeypatch.setattr(settings, "stripe_secret_key", "")
    self_serve.stripe_customer_id = "cus_unconfigured"
    db_session.commit()

    response = _route_client(db_session, self_serve).post("/api/billing/self/portal")

    assert response.status_code == 503


def test_spend_cap_alerts_fire_at_80_and_100_percent_once(db_session, admin_user):
    from backend.models.usage.billing import UsageAllowanceAlert
    from backend.modules.metering.alerts import SPEND_CAP_METRIC, send_allowance_alerts

    tenant = Tenant(
        name="capped-alerts",
        slug=f"capped-alerts-{uuid.uuid4().hex[:6]}",
        spend_cap_usd=Decimal("10.00"),
        month_to_date_microusd=8_500_000,
        month_to_date_at=datetime.now(timezone.utc),
    )
    db_session.add(tenant)
    db_session.flush()

    send_allowance_alerts(db_session)
    send_allowance_alerts(db_session)
    tenant.month_to_date_microusd = 10_000_000
    db_session.add(tenant)
    send_allowance_alerts(db_session)

    thresholds = db_session.exec(
        select(UsageAllowanceAlert.threshold).where(
            UsageAllowanceAlert.tenant_id == tenant.id,
            UsageAllowanceAlert.metric == SPEND_CAP_METRIC,
        )
    ).all()
    assert sorted(thresholds) == [80, 100]


def test_spend_cap_refresh_re_rates_only_tenants_whose_usage_moved(db_session, self_serve):
    from backend.modules.billing.state import refresh_month_to_date

    # The fixture's admission is stamped at 01:00 on the 1st, so "now" must
    # be after it: the 2nd at 06:00 always is.
    first = datetime.now(timezone.utc).replace(day=2, hour=6, minute=0, second=0, microsecond=0)
    refresh_month_to_date(db_session, now=first)
    db_session.refresh(self_serve)
    assert self_serve.month_to_date_at == first
    assert self_serve.month_to_date_microusd == 3_000_000  # 10 hours over at $0.30

    idle = first + timedelta(minutes=1)
    refresh_month_to_date(db_session, now=idle)
    db_session.refresh(self_serve)
    assert self_serve.month_to_date_at == first

    settled = idle + timedelta(seconds=30)
    db_session.add(
        UsageAdmission(
            tenant_id=self_serve.id,
            operation_id=uuid.uuid4(),
            metric="compute_ms",
            reserved=0,
            actual=10 * HOUR_MS,
            status="completed",
            payer="lodge",
            started_at=settled,
            settled_at=settled,
        )
    )
    db_session.flush()
    moved = idle + timedelta(minutes=1)
    refresh_month_to_date(db_session, now=moved)
    db_session.refresh(self_serve)
    assert self_serve.month_to_date_at == moved
    assert self_serve.month_to_date_microusd == 6_000_000
