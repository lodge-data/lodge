"""Close a Stripe-billed tenant's month: finalize, then charge the card.

Lodge rates the month (``backend.modules.metering.invoices``). For a tenant
with a Stripe customer the daily task finalizes last month's draft once no
priced usage is unsettled, then:

* a zero invoice is recorded and never sent;
* an amount under ``MIN_CHARGE_MICROUSD`` is ``deferred`` and carried into a
  later charge, because Stripe's fee would take most of it;
* deferred amounts are charged with the month that brings the total to the
  minimum, with the third month carried, or with the last month of a plan
  that ended, whichever is first (Stripe cannot charge less than
  ``STRIPE_MIN_CHARGE_MICROUSD``, so a smaller total waits);
* a charge is one Stripe invoice with one line per rated line of every month
  it covers, charged to the customer's default card.

Each step is safe to repeat: the Stripe invoice is created under an
idempotency key, its id is committed before any line is added, lines already
on it are not added again, and finalize and pay act only on the state Stripe
reports.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import stripe
from sqlmodel import Session, col, select
from stripe.params import InvoiceItemCreateParams, InvoiceItemListParams

from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.billing.payments import apply_invoice, outcome_of
from backend.modules.billing.stripe_api import BillingError, as_dict, stripe_client
from backend.modules.metering.invoices import (
    InvoiceError,
    finalize,
    month_bounds,
    previous_month,
    refresh_draft,
)

logger = logging.getLogger(__name__)

MIN_CHARGE_MICROUSD = 5_000_000
STRIPE_MIN_CHARGE_MICROUSD = 500_000
MAX_CARRIED_MONTHS = 3
AUTO_FINALIZER = "billing:month-close"

_METRIC_NAMES = {
    "compute_ms": "Compute",
    "database_bytes": "Database storage",
    "storage_bytes": "File storage",
    "egress_bytes": "Data transfer out",
}


def stripe_tenants(session: Session) -> list[uuid.UUID]:
    return list(
        session.exec(
            select(Tenant.id).where(
                Tenant.status == "active", col(Tenant.stripe_customer_id).is_not(None)
            )
        ).all()
    )


def finalize_month(
    session: Session, tenant_id: uuid.UUID, *, now: datetime | None = None
) -> TenantInvoice | None:
    """Finalize the tenant's last closed month, or None while usage is unsettled."""
    now = now or datetime.now(timezone.utc)
    period = previous_month(now)
    invoice = session.exec(
        select(TenantInvoice).where(
            TenantInvoice.tenant_id == tenant_id, TenantInvoice.period_start == period
        )
    ).first()
    if invoice is not None and invoice.status == "finalized":
        return invoice
    try:
        if invoice is None:
            invoice = refresh_draft(session, tenant_id, period, now=now)
        return finalize(session, invoice.id, operator=AUTO_FINALIZER)
    except InvoiceError as exc:
        logger.warning("Month close for tenant %s waits: %s", tenant_id, exc)
        return None


def _months_between(earlier: datetime, later: datetime) -> int:
    return (later.year - earlier.year) * 12 + later.month - earlier.month


def _is_final_month(session: Session, invoice: TenantInvoice) -> bool:
    """Whether the month is the last one of a plan that ended; nothing is carried past it."""
    tenant = session.get(Tenant, invoice.tenant_id)
    if tenant is None or tenant.billing_state != "canceled" or tenant.canceled_at is None:
        return False
    return invoice.period_start >= month_bounds(tenant.canceled_at)[0]


def charge_group(session: Session, invoice: TenantInvoice) -> list[TenantInvoice]:
    """Decide what a newly finalized month collects; returns the invoices to charge.

    Marks the month ``none`` (zero) or ``deferred`` (carried) when nothing is
    charged now. Already collected months return an empty list.
    """
    if invoice.status != "finalized" or invoice.stripe_invoice_id is not None:
        return []
    if invoice.payment_status not in {"none", "deferred"}:
        return []
    carried = list(
        session.exec(
            select(TenantInvoice)
            .where(
                TenantInvoice.tenant_id == invoice.tenant_id,
                TenantInvoice.payment_status == "deferred",
                col(TenantInvoice.stripe_invoice_id).is_(None),
                TenantInvoice.id != invoice.id,
            )
            .order_by(col(TenantInvoice.period_start))
            .with_for_update()
        ).all()
    )
    group = carried + ([invoice] if invoice.total_microusd > 0 else [])
    due = sum(row.total_microusd for row in group)
    if invoice.total_microusd == 0:
        invoice.payment_status = "none"
        session.add(invoice)
    if not group:
        return []
    span = _months_between(group[0].period_start, invoice.period_start) + 1
    final = _is_final_month(session, invoice)
    if due >= MIN_CHARGE_MICROUSD or (
        (final or span >= MAX_CARRIED_MONTHS) and due >= STRIPE_MIN_CHARGE_MICROUSD
    ):
        return group
    for row in group:
        row.payment_status = "deferred"
        session.add(row)
    return []


def _line_items(invoice: TenantInvoice) -> list[tuple[str, int, str]]:
    """(line key, amount in cents, description) for each charged line."""
    month = invoice.period_start.strftime("%B %Y")
    items = []
    for index, line in enumerate(invoice.lines):
        amount = int(line["amount_microusd"]) // 10_000
        if amount <= 0:
            continue
        if line["kind"] == "usage":
            name = _METRIC_NAMES.get(line["metric"], line["metric"].replace("_", " "))
            description = (
                f"{month}: {name}, {Decimal(str(line['overage_units'])):.2f} "
                f"{line['unit']} over the {Decimal(str(line['included_units'])):.2f} included, "
                f"at ${Decimal(str(line['overage_usd_per_unit'])):.2f} per {line['unit']}"
            )
        else:
            description = f"{month}: {line.get('description') or line['kind']}"
        items.append((f"{invoice.id}:{index}", amount, description))
    return items


def open_charge(session: Session, tenant: Tenant, group: list[TenantInvoice]) -> str:
    """Create (or recover) the Stripe invoice for ``group`` and record its id.

    The caller commits before ``complete_charge`` so the Stripe id survives a
    failure in a later step.
    """
    if not tenant.stripe_customer_id:
        raise InvoiceError("The tenant has no Stripe customer")
    anchor = group[-1]
    periods = ", ".join(row.period_start.strftime("%B %Y") for row in group)
    created = stripe_client().invoices.create(
        params={
            "customer": tenant.stripe_customer_id,
            "collection_method": "charge_automatically",
            "currency": "usd",
            "auto_advance": False,
            "pending_invoice_items_behavior": "exclude",
            "description": f"Lodge usage for {periods}",
            "metadata": {
                "lodge_tenant_id": str(tenant.id),
                "lodge_invoice_ids": ",".join(str(row.id) for row in group),
            },
        },
        options={"idempotency_key": f"lodge-charge-{anchor.id}"},
    )
    for row in group:
        row.stripe_invoice_id = created.id
        row.payment_status = "open"
        session.add(row)
    session.flush()
    return created.id


def complete_charge(session: Session, tenant: Tenant, stripe_invoice_id: str) -> None:
    """Add any missing lines, finalize, and charge the default card."""
    customer_id = tenant.stripe_customer_id
    if customer_id is None:
        raise BillingError(f"Tenant {tenant.id} has no Stripe customer to charge")
    client = stripe_client()
    rows = list(
        session.exec(
            select(TenantInvoice)
            .where(TenantInvoice.stripe_invoice_id == stripe_invoice_id)
            .order_by(col(TenantInvoice.period_start))
        ).all()
    )
    current = as_dict(client.invoices.retrieve(stripe_invoice_id))
    if current.get("status") == "draft":
        present = {
            (item.get("metadata") or {}).get("lodge_line")
            for item in _invoice_items(client, stripe_invoice_id)
        }
        for row in rows:
            for key, amount, description in _line_items(row):
                if key in present:
                    continue
                item: InvoiceItemCreateParams = {
                    "customer": customer_id,
                    "invoice": stripe_invoice_id,
                    "currency": "usd",
                    "amount": amount,
                    "description": description,
                    "metadata": {"lodge_line": key, "lodge_tenant_id": str(tenant.id)},
                }
                client.invoice_items.create(
                    params=item, options={"idempotency_key": f"lodge-line-{key}"}
                )
        current = as_dict(
            client.invoices.finalize_invoice(stripe_invoice_id, params={"auto_advance": True})
        )
    outcome = outcome_of(current)
    error_code: str | None = None
    if current.get("status") == "open" and not current.get("attempt_count"):
        try:
            current = as_dict(client.invoices.pay(stripe_invoice_id))
            outcome = outcome_of(current)
        except (stripe.CardError, stripe.InvalidRequestError) as exc:
            # A declined card (Stripe records the attempt and retries) or no
            # card on file (nothing to retry until one is added). Either way
            # the charge failed now.
            logger.warning("Charge of %s failed: %s", stripe_invoice_id, exc)
            error_code = exc.code if isinstance(exc.code, str) else None
            current = as_dict(client.invoices.retrieve(stripe_invoice_id))
            outcome = "payment_failed" if current.get("status") == "open" else outcome_of(current)
    apply_invoice(session, current, outcome, error_code=error_code)


def _invoice_items(client: stripe.StripeClient, stripe_invoice_id: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    params: InvoiceItemListParams = {"invoice": stripe_invoice_id, "limit": 100}
    while True:
        page = as_dict(client.invoice_items.list(params=params))
        items.extend(page.get("data") or [])
        if not page.get("has_more") or not items:
            return items
        params["starting_after"] = items[-1]["id"]
