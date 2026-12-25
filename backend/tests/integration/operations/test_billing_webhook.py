"""The Stripe webhook: signature check, exactly-once events, and each handled type."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import StripeEvent, TenantInvoice
from backend.tests.support.fake_stripe import install_fake_stripe, signed_headers

pytestmark = pytest.mark.integration

AUGUST = datetime(2026, 8, 1, tzinfo=timezone.utc)
SEPTEMBER = datetime(2026, 9, 1, tzinfo=timezone.utc)
URL = "/api/billing/stripe/webhook"


@pytest.fixture
def fake_stripe(monkeypatch):
    return install_fake_stripe(monkeypatch)


@pytest.fixture
def client(db_session):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.billing import router
    from backend.core.db.session import set_session_factory

    class _Bound:
        def __enter__(self):
            return db_session

        def __exit__(self, *_):
            return None

    set_session_factory(lambda: _Bound())
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def _tenant(db_session, *, customer_id: str | None = None, state: str = "active") -> Tenant:
    tenant = Tenant(
        name="webhook",
        slug=f"webhook-{uuid.uuid4().hex[:6]}",
        stripe_customer_id=customer_id,
        billing_state=state,
        billing_state_changed_at=datetime.now(timezone.utc),
    )
    db_session.add(tenant)
    db_session.flush()
    return tenant


def _charged_invoice(db_session, tenant: Tenant, stripe_invoice_id: str, status="open"):
    invoice = TenantInvoice(
        tenant_id=tenant.id,
        period_start=AUGUST,
        period_end=SEPTEMBER,
        status="finalized",
        lines=[],
        unsettled=[],
        total_microusd=9_000_000,
        stripe_invoice_id=stripe_invoice_id,
        payment_status=status,
    )
    db_session.add(invoice)
    db_session.flush()
    return invoice


def _event(event_type: str, obj: dict, event_id: str | None = None) -> bytes:
    return json.dumps(
        {
            "id": event_id or f"evt_{uuid.uuid4().hex}",
            "object": "event",
            "type": event_type,
            "data": {"object": obj},
        }
    ).encode()


def _post(client, payload: bytes, headers: dict | None = None):
    return client.post(
        URL, content=payload, headers=headers if headers is not None else signed_headers(payload)
    )


def test_unsigned_and_wrongly_signed_events_are_refused(client, fake_stripe, db_session):
    payload = _event("invoice.paid", {"id": "in_x"})

    assert _post(client, payload, headers={}).status_code == 400
    forged = signed_headers(payload, secret="whsec_attacker")
    assert _post(client, payload, headers=forged).status_code == 400
    tampered = signed_headers(payload)
    assert _post(client, payload + b" ", headers=tampered).status_code == 400
    assert db_session.exec(select(StripeEvent)).all() == []


def test_webhook_is_unavailable_until_the_secret_is_set(client, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "stripe_webhook_secret", "")
    payload = _event("invoice.paid", {"id": "in_x"})

    response = _post(client, payload)

    assert response.status_code == 503


def test_payment_failure_then_payment_restores_the_tenant(client, fake_stripe, db_session):
    tenant = _tenant(db_session, customer_id=fake_stripe.add_customer())
    invoice = _charged_invoice(db_session, tenant, "in_failing")
    db_session.commit()
    failed = {
        "id": "in_failing",
        "status": "open",
        "attempt_count": 1,
        "hosted_invoice_url": "https://invoice.stripe.test/in_failing",
    }

    response = _post(client, _event("invoice.payment_failed", failed))

    assert response.status_code == 200 and response.json() == {"outcome": "applied"}
    db_session.refresh(tenant)
    db_session.refresh(invoice)
    assert tenant.billing_state == "past_due" and invoice.payment_status == "failed"

    paid = {**failed, "status": "paid", "status_transitions": {"paid_at": 1_790_000_000}}
    assert _post(client, _event("invoice.paid", paid)).status_code == 200
    db_session.refresh(tenant)
    db_session.refresh(invoice)
    assert tenant.billing_state == "active"
    assert invoice.payment_status == "paid"
    assert invoice.paid_at == datetime.fromtimestamp(1_790_000_000, tz=timezone.utc)


def test_a_replayed_event_is_applied_once(client, fake_stripe, db_session):
    tenant = _tenant(db_session, customer_id=fake_stripe.add_customer())
    _charged_invoice(db_session, tenant, "in_replayed")
    db_session.commit()
    payload = _event(
        "invoice.payment_failed",
        {"id": "in_replayed", "status": "open", "attempt_count": 1},
        event_id="evt_replayed",
    )

    first = _post(client, payload)
    second = _post(client, payload)

    assert first.json() == {"outcome": "applied"}
    assert second.json() == {"outcome": "duplicate"}
    [row] = db_session.exec(select(StripeEvent).where(StripeEvent.id == "evt_replayed")).all()
    assert row.tenant_id == tenant.id and row.outcome == "applied"


def test_uncollectible_invoice_restricts_the_tenant(client, fake_stripe, db_session):
    tenant = _tenant(db_session, customer_id=fake_stripe.add_customer(), state="past_due")
    _charged_invoice(db_session, tenant, "in_lost", status="failed")
    db_session.commit()

    _post(
        client, _event("invoice.marked_uncollectible", {"id": "in_lost", "status": "uncollectible"})
    )

    db_session.refresh(tenant)
    assert tenant.billing_state == "restricted"


def test_invoices_lodge_did_not_create_are_ignored(client, fake_stripe, db_session):
    response = _post(client, _event("invoice.paid", {"id": "in_manual", "status": "paid"}))

    assert response.json() == {"outcome": "not_lodge_invoice"}


def test_unhandled_event_types_are_recorded(client, fake_stripe, db_session):
    response = _post(client, _event("customer.updated", {"id": "cus_x"}))

    assert response.json() == {"outcome": "unhandled"}


def test_checkout_setup_session_saves_the_card_for_a_named_tenant(client, fake_stripe, db_session):
    tenant = _tenant(db_session)
    db_session.commit()
    customer_id = fake_stripe.add_customer()
    method_id = fake_stripe.add_card(customer_id, fingerprint="fp_checkout")
    session_obj = {
        "id": "cs_test_1",
        "mode": "setup",
        "customer": customer_id,
        "setup_intent": fake_stripe.add_setup_intent(method_id),
        "client_reference_id": str(tenant.id),
        "metadata": {},
    }

    response = _post(client, _event("checkout.session.completed", session_obj))

    assert response.json() == {"outcome": "card_saved"}
    db_session.refresh(tenant)
    assert tenant.stripe_customer_id == customer_id
    assert tenant.card_fingerprint == "fp_checkout"
    default = fake_stripe.customers_by_id[customer_id]["invoice_settings"]
    assert default["default_payment_method"] == method_id


def test_checkout_setup_without_a_workspace_changes_nothing(
    client, fake_stripe, db_session
):
    from backend.modules.billing.webhook import read_card_setup

    customer_id = fake_stripe.add_customer()
    method_id = fake_stripe.add_card(customer_id, fingerprint="fp_signup")
    session_obj = {
        "id": "cs_signup",
        "mode": "setup",
        "customer": customer_id,
        "setup_intent": fake_stripe.add_setup_intent(method_id),
        "metadata": {"signup_id": "sig_1"},
    }

    response = _post(client, _event("checkout.session.completed", session_obj))

    assert response.json() == {"outcome": "unknown_tenant"}
    setup = read_card_setup(session_obj)
    assert setup.tenant_id is None and setup.customer_id == customer_id
    assert setup.payment_method_id == method_id and setup.card_fingerprint == "fp_signup"
    assert setup.metadata == {"signup_id": "sig_1"}


def test_checkout_payment_mode_sessions_are_ignored(client, fake_stripe):
    response = _post(client, _event("checkout.session.completed", {"id": "cs", "mode": "payment"}))

    assert response.json() == {"outcome": "ignored_mode"}


def test_a_new_card_retries_failed_invoices(client, fake_stripe, db_session):
    customer_id = fake_stripe.add_customer()
    tenant = _tenant(db_session, customer_id=customer_id, state="past_due")
    invoice = _charged_invoice(db_session, tenant, "in_retry", status="failed")
    db_session.commit()
    fake_stripe.invoices_by_id["in_retry"] = {
        "id": "in_retry",
        "status": "open",
        "attempt_count": 1,
        "status_transitions": {"paid_at": None},
    }
    method_id = fake_stripe.add_card(customer_id, fingerprint="fp_new")

    response = _post(
        client, _event("payment_method.attached", fake_stripe.payment_methods_by_id[method_id])
    )

    assert response.json() == {"outcome": "card_recorded"}
    db_session.refresh(tenant)
    db_session.refresh(invoice)
    assert invoice.payment_status == "paid" and tenant.billing_state == "active"
    assert tenant.card_fingerprint == "fp_new"
    default = fake_stripe.customers_by_id[customer_id]["invoice_settings"]
    assert default["default_payment_method"] == method_id


def test_a_failing_handler_records_nothing_so_stripe_redelivers(
    client, fake_stripe, db_session, monkeypatch
):
    from backend.modules.billing import webhook

    def boom(_session, _obj):
        raise RuntimeError("handler failed")

    monkeypatch.setitem(webhook.HANDLERS, "invoice.paid", boom)
    payload = _event("invoice.paid", {"id": "in_boom"}, event_id="evt_boom")

    with pytest.raises(RuntimeError):
        _post(client, payload)

    db_session.rollback()
    assert db_session.get(StripeEvent, "evt_boom") is None
