"""Self-serve month close: finalize, charge through Stripe, roll forward, dunning."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import col, select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.models.usage.billing import TenantInvoice
from backend.models.usage.events import UsageEvent
from backend.modules.metering.presets import STARTER_PRESET
from backend.tests.support.fake_stripe import install_fake_stripe

pytestmark = pytest.mark.integration

HOUR_MS = 3_600_000
JULY = datetime(2026, 7, 1, tzinfo=timezone.utc)
AUGUST = datetime(2026, 8, 1, tzinfo=timezone.utc)
SEPTEMBER = datetime(2026, 9, 1, tzinfo=timezone.utc)
OCTOBER = datetime(2026, 10, 1, tzinfo=timezone.utc)
NOVEMBER = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.fixture
def fake_stripe(monkeypatch):
    return install_fake_stripe(monkeypatch)


def _self_serve_tenant(db_session, fake, slug: str) -> Tenant:
    customer_id = fake.add_customer()
    method_id = fake.add_card(customer_id)
    fake.customers_by_id[customer_id]["invoice_settings"]["default_payment_method"] = method_id
    tenant = Tenant(
        name=slug,
        slug=f"{slug}-{uuid.uuid4().hex[:6]}",
        plan="starter",
        settings_json=STARTER_PRESET.tenant_settings(),
        stripe_customer_id=customer_id,
        card_fingerprint="fp_test",
    )
    db_session.add(tenant)
    db_session.flush()
    # Both capacity gauges are sampled for every tenant; an empty workspace reads 0.
    for metric in ("storage_bytes", "database_bytes"):
        db_session.add(UsageEvent(tenant_id=tenant.id, metric=metric, quantity=0, emitted_at=JULY))
    db_session.flush()
    return tenant


def _compute_hours(db_session, tenant: Tenant, hours: float, month: datetime) -> None:
    at = month + timedelta(days=2)
    db_session.add(
        UsageAdmission(
            tenant_id=tenant.id,
            operation_id=uuid.uuid4(),
            metric="compute_ms",
            reserved=0,
            actual=int(hours * HOUR_MS),
            status="completed",
            payer="lodge",
            started_at=at,
            settled_at=at,
        )
    )
    db_session.flush()


def _invoices(db_session, tenant: Tenant) -> list[TenantInvoice]:
    return list(
        db_session.exec(
            select(TenantInvoice)
            .where(TenantInvoice.tenant_id == tenant.id)
            .order_by(col(TenantInvoice.period_start))
        ).all()
    )


def _close(db_session, now: datetime) -> int:
    from backend.modules.billing.tasks import close_months

    return close_months(db_session, now=now)


def test_month_close_finalizes_and_charges_the_overage(db_session, fake_stripe):
    tenant = _self_serve_tenant(db_session, fake_stripe, "charged")
    # 20 included hours, 50 used: 30 hours over at $0.30 is $9.00.
    _compute_hours(db_session, tenant, 50, AUGUST)

    _close(db_session, SEPTEMBER + timedelta(days=1))

    [invoice] = _invoices(db_session, tenant)
    assert invoice.status == "finalized" and invoice.finalized_by == "billing:month-close"
    assert invoice.total_microusd == 9_000_000
    assert invoice.payment_status == "paid" and invoice.paid_at is not None
    stripe_invoice = fake_stripe.invoices_by_id[invoice.stripe_invoice_id]
    assert stripe_invoice["metadata"]["lodge_invoice_ids"] == str(invoice.id)
    [item] = fake_stripe.items
    assert item["amount"] == 900 and item["invoice"] == invoice.stripe_invoice_id
    assert "Compute, 30.00 vCPU-hour over the 20.00 included" in item["description"]
    assert invoice.hosted_invoice_url == f"https://invoice.stripe.test/{invoice.stripe_invoice_id}"


def test_month_close_is_idempotent(db_session, fake_stripe):
    tenant = _self_serve_tenant(db_session, fake_stripe, "repeat")
    _compute_hours(db_session, tenant, 50, AUGUST)
    now = SEPTEMBER + timedelta(days=1)

    _close(db_session, now)
    _close(db_session, now)

    assert len(_invoices(db_session, tenant)) == 1
    assert fake_stripe.calls.count("invoices.create") == 1
    assert fake_stripe.calls.count("invoices.pay") == 1
    assert len(fake_stripe.items) == 1


def test_zero_invoice_is_recorded_and_never_sent(db_session, fake_stripe):
    tenant = _self_serve_tenant(db_session, fake_stripe, "zero")
    _compute_hours(db_session, tenant, 5, AUGUST)

    _close(db_session, SEPTEMBER + timedelta(days=1))

    [invoice] = _invoices(db_session, tenant)
    assert invoice.status == "finalized" and invoice.total_microusd == 0
    assert invoice.payment_status == "none" and invoice.stripe_invoice_id is None
    assert "invoices.create" not in fake_stripe.calls


def test_small_amounts_roll_forward_until_they_reach_the_minimum(db_session, fake_stripe):
    tenant = _self_serve_tenant(db_session, fake_stripe, "rolled")
    _compute_hours(db_session, tenant, 30, AUGUST)  # $3.00
    _compute_hours(db_session, tenant, 30, SEPTEMBER)  # $3.00

    _close(db_session, SEPTEMBER + timedelta(days=1))
    [august] = _invoices(db_session, tenant)
    assert august.payment_status == "deferred" and august.stripe_invoice_id is None
    assert "invoices.create" not in fake_stripe.calls

    _close(db_session, OCTOBER + timedelta(days=1))
    august, september = _invoices(db_session, tenant)
    assert august.stripe_invoice_id == september.stripe_invoice_id is not None
    assert august.payment_status == september.payment_status == "paid"
    assert sorted(item["amount"] for item in fake_stripe.items) == [300, 300]


def test_carried_amounts_are_charged_on_the_third_month_even_under_the_minimum(
    db_session, fake_stripe
):
    tenant = _self_serve_tenant(db_session, fake_stripe, "third-month")
    for month in (AUGUST, SEPTEMBER, OCTOBER):
        _compute_hours(db_session, tenant, 24, month)  # $1.20 each

    _close(db_session, SEPTEMBER + timedelta(days=1))
    _close(db_session, OCTOBER + timedelta(days=1))
    assert {row.payment_status for row in _invoices(db_session, tenant)} == {"deferred"}

    _close(db_session, NOVEMBER + timedelta(days=1))
    rows = _invoices(db_session, tenant)
    assert len({row.stripe_invoice_id for row in rows}) == 1
    assert {row.payment_status for row in rows} == {"paid"}


def test_unsettled_usage_holds_month_close(db_session, fake_stripe):
    tenant = _self_serve_tenant(db_session, fake_stripe, "unsettled")
    db_session.add(
        UsageAdmission(
            tenant_id=tenant.id,
            operation_id=uuid.uuid4(),
            metric="compute_ms",
            reserved=HOUR_MS,
            status="reserved",
            payer="lodge",
            started_at=AUGUST + timedelta(days=3),
        )
    )
    db_session.flush()

    _close(db_session, SEPTEMBER + timedelta(days=1))

    [draft] = _invoices(db_session, tenant)
    assert draft.status == "draft" and draft.payment_status == "none"
    assert fake_stripe.calls == []


def test_declined_card_goes_past_due_then_restricted_then_active_when_paid(db_session, fake_stripe):
    from backend.modules.billing.payments import apply_invoice
    from backend.modules.billing.state import restrict_overdue

    tenant = _self_serve_tenant(db_session, fake_stripe, "dunning")
    _compute_hours(db_session, tenant, 50, AUGUST)
    fake_stripe.decline = "card_declined"
    closed_at = SEPTEMBER + timedelta(days=1)

    _close(db_session, closed_at)

    db_session.refresh(tenant)
    [invoice] = _invoices(db_session, tenant)
    assert invoice.payment_status == "failed"
    assert tenant.billing_state == "past_due"

    assert (
        restrict_overdue(db_session, now=tenant.billing_state_changed_at + timedelta(days=6)) == 0
    )
    assert (
        restrict_overdue(db_session, now=tenant.billing_state_changed_at + timedelta(days=7)) == 1
    )
    db_session.refresh(tenant)
    assert tenant.billing_state == "restricted"

    stripe_invoice = fake_stripe.invoices_by_id[invoice.stripe_invoice_id]
    stripe_invoice.update(status="paid", status_transitions={"paid_at": 1_790_000_000})
    apply_invoice(db_session, stripe_invoice, "paid")
    db_session.refresh(tenant)
    assert tenant.billing_state == "active"
    assert invoice.payment_status == "paid"


def test_reconciliation_applies_an_outcome_a_webhook_missed(db_session, fake_stripe):
    from backend.modules.billing.tasks import reconcile_open_invoices

    tenant = _self_serve_tenant(db_session, fake_stripe, "reconciled")
    _compute_hours(db_session, tenant, 50, AUGUST)
    fake_stripe.decline = "card_declined"
    _close(db_session, SEPTEMBER + timedelta(days=1))
    [invoice] = _invoices(db_session, tenant)
    # Stripe's Smart Retries collect the invoice; the webhook never arrives.
    fake_stripe.invoices_by_id[invoice.stripe_invoice_id]["status"] = "paid"

    assert reconcile_open_invoices(db_session) >= 1

    db_session.refresh(invoice)
    db_session.refresh(tenant)
    assert invoice.payment_status == "paid" and tenant.billing_state == "active"


def test_reconciliation_completes_a_charge_interrupted_before_finalize(db_session, fake_stripe):
    from backend.modules.billing.charging import charge_group, finalize_month, open_charge
    from backend.modules.billing.tasks import reconcile_open_invoices

    tenant = _self_serve_tenant(db_session, fake_stripe, "interrupted")
    _compute_hours(db_session, tenant, 50, AUGUST)
    invoice = finalize_month(db_session, tenant.id, now=SEPTEMBER + timedelta(days=1))
    open_charge(db_session, tenant, charge_group(db_session, invoice))
    db_session.commit()
    assert fake_stripe.items == []

    reconcile_open_invoices(db_session)

    db_session.refresh(invoice)
    assert invoice.payment_status == "paid" and len(fake_stripe.items) == 1


def test_tenants_without_a_stripe_customer_keep_manual_invoicing(db_session, fake_stripe):
    tenant = Tenant(
        name="manual",
        slug=f"manual-{uuid.uuid4().hex[:6]}",
        settings_json={
            "billing": {"monthly_price_usd": 1500},
            "resources": {"allowances": []},
        },
    )
    db_session.add(tenant)
    db_session.flush()

    _close(db_session, SEPTEMBER + timedelta(days=1))

    assert _invoices(db_session, tenant) == []
