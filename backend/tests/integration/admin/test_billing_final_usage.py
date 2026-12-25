"""Deleting a Stripe-billed organization bills the usage it owes.

The deletion freezes the months as finalized invoices in its own
transaction; the purge charges them once the deletion has committed.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import col, select

from backend.models.audit.logs import AuditLog
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.models.usage.billing import TenantInvoice
from backend.models.usage.events import UsageEvent
from backend.modules.billing import closure
from backend.modules.billing.closure import (
    DELETION_FINALIZER,
    FINAL_USAGE_CHARGED,
    charge_final_usage,
    freeze_final_usage,
)
from backend.modules.metering.presets import FREE_PRESET, STARTER_PRESET
from backend.tests.support.fake_stripe import install_fake_stripe

pytestmark = pytest.mark.integration

HOUR_MS = 3_600_000
AUGUST = datetime(2026, 8, 1, tzinfo=timezone.utc)
SEPTEMBER = datetime(2026, 9, 1, tzinfo=timezone.utc)
DELETED_AT = SEPTEMBER + timedelta(days=10)


@pytest.fixture
def fake_stripe(monkeypatch):
    return install_fake_stripe(monkeypatch)


def _organization(db_session, fake, *, created: datetime = AUGUST) -> Tenant:
    customer_id = fake.add_customer()
    method_id = fake.add_card(customer_id)
    fake.customers_by_id[customer_id]["invoice_settings"]["default_payment_method"] = method_id
    tenant = Tenant(
        name="leaving",
        slug=f"leaving-{uuid.uuid4().hex[:6]}",
        plan="starter",
        settings_json=STARTER_PRESET.tenant_settings(),
        stripe_customer_id=customer_id,
        card_fingerprint="fp_test",
        created_at=created,
    )
    db_session.add(tenant)
    db_session.flush()
    for metric in ("storage_bytes", "database_bytes"):
        db_session.add(
            UsageEvent(tenant_id=tenant.id, metric=metric, quantity=0, emitted_at=created)
        )
    db_session.flush()
    return tenant


def _compute_hours(
    db_session, tenant: Tenant, hours: float, at: datetime, *, settled: bool = True
) -> None:
    db_session.add(
        UsageAdmission(
            tenant_id=tenant.id,
            operation_id=uuid.uuid4(),
            metric="compute_ms",
            reserved=0 if settled else int(hours * HOUR_MS),
            actual=int(hours * HOUR_MS) if settled else None,
            status="completed" if settled else "reserved",
            payer="lodge",
            started_at=at,
            settled_at=at if settled else None,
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


def _frozen(db_session, tenant: Tenant) -> dict:
    """Freeze at deletion and commit, as the deletion's transaction does."""
    outcome = freeze_final_usage(db_session, tenant, now=DELETED_AT).outcome
    db_session.commit()
    return outcome


def _charge_audits(db_session, tenant: Tenant) -> list[AuditLog]:
    return list(
        db_session.exec(
            select(AuditLog).where(
                AuditLog.event_type == FINAL_USAGE_CHARGED, AuditLog.target_id == str(tenant.id)
            )
        ).all()
    )


def test_deletion_freezes_the_month_so_far_and_an_unclosed_last_month_without_charging(
    db_session, fake_stripe
):
    tenant = _organization(db_session, fake_stripe)
    # 20 included hours a month: August is 10 over ($3.00), September so far 30 over ($9.00).
    _compute_hours(db_session, tenant, 30, AUGUST + timedelta(days=3))
    _compute_hours(db_session, tenant, 50, SEPTEMBER + timedelta(days=2))

    final = freeze_final_usage(db_session, tenant, now=DELETED_AT)

    august, september = _invoices(db_session, tenant)
    # Each frozen month is audited; the caller delivers the events after commit.
    assert len(final.audit_event_ids) == 2
    assert final.outcome["status"] == "to_charge"
    assert final.outcome["amount_microusd"] == 12_000_000
    assert final.outcome["periods"] == ["2026-08-01", "2026-09-01"]
    assert (august.total_microusd, september.total_microusd) == (3_000_000, 9_000_000)
    assert september.period_end == DELETED_AT
    assert {august.finalized_by, september.finalized_by} == {DELETION_FINALIZER}
    # Nothing is charged until the deletion has committed and the purge runs.
    assert "invoices.create" not in fake_stripe.calls


def test_the_purge_charges_the_frozen_months_on_one_invoice_and_audits_it(db_session, fake_stripe):
    tenant = _organization(db_session, fake_stripe)
    _compute_hours(db_session, tenant, 30, AUGUST + timedelta(days=3))
    _compute_hours(db_session, tenant, 50, SEPTEMBER + timedelta(days=2))
    _frozen(db_session, tenant)

    outcome = charge_final_usage(db_session, tenant.id)

    assert outcome is not None and outcome["status"] == "paid"
    assert outcome["amount_microusd"] == 12_000_000
    august, september = _invoices(db_session, tenant)
    [stripe_invoice_id] = outcome["stripe_invoice_ids"]
    assert august.stripe_invoice_id == september.stripe_invoice_id == stripe_invoice_id
    assert fake_stripe.invoices_by_id[stripe_invoice_id]["status"] == "paid"
    assert sorted(item["amount"] for item in fake_stripe.items) == [300, 900]
    [audit] = _charge_audits(db_session, tenant)
    assert audit.details["status"] == "paid"
    assert audit.tenant_id == tenant.id


def test_a_purge_that_dies_mid_charge_is_retried_without_charging_twice(
    db_session, fake_stripe, monkeypatch
):
    tenant = _organization(db_session, fake_stripe, created=SEPTEMBER)
    _compute_hours(db_session, tenant, 50, SEPTEMBER + timedelta(days=2))
    _frozen(db_session, tenant)
    real_open_charge = closure.open_charge

    def dies_after_stripe(*args, **kwargs):
        real_open_charge(*args, **kwargs)
        raise RuntimeError("worker died before the Stripe invoice id was saved")

    monkeypatch.setattr(closure, "open_charge", dies_after_stripe)
    with pytest.raises(RuntimeError):
        charge_final_usage(db_session, tenant.id)
    db_session.rollback()
    monkeypatch.setattr(closure, "open_charge", real_open_charge)

    outcome = charge_final_usage(db_session, tenant.id)

    assert outcome is not None and outcome["status"] == "paid"
    # The frozen invoice's id keys Stripe's idempotency: one Stripe invoice, one line.
    assert len(fake_stripe.invoices_by_id) == 1
    assert [item["amount"] for item in fake_stripe.items] == [900]
    # A purge retried after a charge that finished has nothing left to charge.
    assert charge_final_usage(db_session, tenant.id) is None
    assert len(_charge_audits(db_session, tenant)) == 1


def test_a_declined_card_leaves_the_invoice_open_on_the_customer(db_session, fake_stripe):
    tenant = _organization(db_session, fake_stripe, created=SEPTEMBER)
    _compute_hours(db_session, tenant, 50, SEPTEMBER + timedelta(days=2))
    _frozen(db_session, tenant)
    fake_stripe.decline = "card_declined"

    outcome = charge_final_usage(db_session, tenant.id)

    assert outcome is not None and outcome["status"] == "payment_failed"
    [invoice] = _invoices(db_session, tenant)
    assert invoice.payment_status == "failed"
    stripe_invoice = fake_stripe.invoices_by_id[outcome["stripe_invoice_ids"][0]]
    assert stripe_invoice["status"] == "open"
    assert stripe_invoice["customer"] == tenant.stripe_customer_id


def test_usage_still_running_at_deletion_is_left_off_and_reported(db_session, fake_stripe):
    tenant = _organization(db_session, fake_stripe, created=SEPTEMBER)
    _compute_hours(db_session, tenant, 50, SEPTEMBER + timedelta(days=2))
    _compute_hours(db_session, tenant, 5, SEPTEMBER + timedelta(days=9), settled=False)

    outcome = freeze_final_usage(db_session, tenant, now=DELETED_AT).outcome

    assert outcome["status"] == "to_charge" and outcome["amount_microusd"] == 9_000_000
    assert [b["metric"] for b in outcome["unsettled"]] == ["compute_ms"]
    assert outcome["unsettled"][0]["reason"] == "unsettled"


def test_usage_within_the_allowance_charges_nothing(db_session, fake_stripe):
    tenant = _organization(db_session, fake_stripe, created=SEPTEMBER)
    _compute_hours(db_session, tenant, 5, SEPTEMBER + timedelta(days=2))

    outcome = _frozen(db_session, tenant)

    assert outcome["status"] == "nothing_due"
    assert charge_final_usage(db_session, tenant.id) is None
    assert "invoices.create" not in fake_stripe.calls
    assert _charge_audits(db_session, tenant) == []


def test_stripe_unreachable_fails_the_purge_run_so_it_retries(db_session, fake_stripe, monkeypatch):
    import stripe

    tenant = _organization(db_session, fake_stripe, created=SEPTEMBER)
    _compute_hours(db_session, tenant, 50, SEPTEMBER + timedelta(days=2))
    _frozen(db_session, tenant)

    def _down(*_args, **_kwargs):
        raise stripe.APIConnectionError("Stripe is unreachable")

    monkeypatch.setattr(type(fake_stripe.invoices), "create", _down)

    with pytest.raises(stripe.APIConnectionError):
        charge_final_usage(db_session, tenant.id)

    # The frozen invoice waits for the next run.
    [invoice] = _invoices(db_session, tenant)
    assert (invoice.stripe_invoice_id, invoice.payment_status) == (None, "none")
    assert _charge_audits(db_session, tenant) == []


def test_a_charge_stripe_refuses_is_audited_and_does_not_raise(
    db_session, fake_stripe, monkeypatch
):
    import stripe

    tenant = _organization(db_session, fake_stripe, created=SEPTEMBER)
    _compute_hours(db_session, tenant, 50, SEPTEMBER + timedelta(days=2))
    _frozen(db_session, tenant)

    def _refused(*_args, **_kwargs):
        raise stripe.InvalidRequestError("No such customer", "customer")

    monkeypatch.setattr(type(fake_stripe.invoices), "create", _refused)

    outcome = charge_final_usage(db_session, tenant.id)

    assert outcome is not None and outcome["status"] == "failed"
    assert "No such customer" in outcome["error"]
    [audit] = _charge_audits(db_session, tenant)
    assert audit.details["status"] == "failed"


def test_an_organization_without_billed_usage_is_not_billed(db_session, fake_stripe):
    tenant = _organization(db_session, fake_stripe, created=SEPTEMBER)
    tenant.plan = "free"
    tenant.settings_json = FREE_PRESET.tenant_settings()
    db_session.add(tenant)
    db_session.flush()

    outcome = freeze_final_usage(db_session, tenant, now=DELETED_AT).outcome

    assert outcome == {"status": "not_billed", "reason": "no_billed_usage"}
    assert _invoices(db_session, tenant) == []
    assert charge_final_usage(db_session, tenant.id) is None
