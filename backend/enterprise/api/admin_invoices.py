"""System-admin review of monthly tenant invoices.

A draft is generated for a closed month, reviewed, then finalized. The preview
rates the current month to date without persisting anything.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.models.tenants.tenants import Tenant
from backend.models.usage.billing import TenantInvoice
from backend.modules.metering.invoices import (
    InvoiceError,
    finalize,
    invoice_csv,
    rate_month,
    refresh_draft,
)

router = APIRouter(
    prefix="/admin/tenant-invoices",
    tags=["admin", "metering"],
    dependencies=[Depends(require_enterprise_admin_entitlement)],
)

_PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"


class InvoiceRead(BaseModel):
    id: uuid.UUID | None
    tenant_id: uuid.UUID
    period_start: datetime
    period_end: datetime
    status: Literal["preview", "draft", "finalized"]
    total_microusd: int
    lines: list[dict[str, Any]]
    unsettled: list[dict[str, Any]]
    generated_at: datetime | None = None
    finalized_at: datetime | None = None
    finalized_by: str | None = None


class InvoiceCreate(BaseModel):
    tenant_id: uuid.UUID
    period: str = Field(pattern=_PERIOD, description="Closed month, YYYY-MM")


def _period(value: str) -> datetime:
    year, month = value.split("-")
    return datetime(int(year), int(month), 1, tzinfo=timezone.utc)


def _read(invoice: TenantInvoice) -> InvoiceRead:
    return InvoiceRead.model_validate(invoice, from_attributes=True)


@router.get("", response_model=list[InvoiceRead])
def list_invoices(
    tenant_id: uuid.UUID = Query(...),
    _admin: AuthUser = Depends(require_system_admin),
) -> list[InvoiceRead]:
    with get_session() as session:
        rows = session.exec(
            select(TenantInvoice)
            .where(TenantInvoice.tenant_id == tenant_id)
            .order_by(col(TenantInvoice.period_start).desc())
        ).all()
        return [_read(row) for row in rows]


@router.get("/preview", response_model=InvoiceRead)
def preview_invoice(
    tenant_id: uuid.UUID = Query(...),
    period: str | None = Query(default=None, pattern=_PERIOD),
    _admin: AuthUser = Depends(require_system_admin),
) -> InvoiceRead:
    """Rate a month (default: this month to date) without saving it."""
    with get_session() as session:
        tenant = session.get(Tenant, tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        start = _period(period) if period else datetime.now(timezone.utc)
        rated = rate_month(session, tenant, start)
        return InvoiceRead(
            id=None,
            tenant_id=tenant_id,
            period_start=rated.period_start,
            period_end=rated.period_end,
            status="preview",
            total_microusd=rated.total_microusd,
            lines=rated.lines,
            unsettled=rated.unsettled,
        )


@router.post("", response_model=InvoiceRead)
def generate_invoice(
    body: InvoiceCreate,
    _admin: AuthUser = Depends(require_system_admin),
) -> InvoiceRead:
    """Create or recompute the draft for a closed month."""
    with get_session() as session:
        try:
            invoice = refresh_draft(session, body.tenant_id, _period(body.period))
        except InvoiceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(invoice)
        return _read(invoice)


@router.get("/{invoice_id}", response_model=InvoiceRead)
def read_invoice(
    invoice_id: uuid.UUID,
    format: Literal["json", "csv"] = Query(default="json"),
    _admin: AuthUser = Depends(require_system_admin),
):
    with get_session() as session:
        invoice = session.get(TenantInvoice, invoice_id)
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if format == "csv":
            name = f"invoice-{invoice.period_start:%Y-%m}-{invoice.tenant_id}.csv"
            return Response(
                content=invoice_csv(invoice),
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="{name}"'},
            )
        return _read(invoice)


@router.post("/{invoice_id}/finalize", response_model=InvoiceRead)
def finalize_invoice(
    invoice_id: uuid.UUID,
    admin: AuthUser = Depends(require_system_admin),
) -> InvoiceRead:
    """Recompute the draft and freeze it. Refused while priced usage is unsettled."""
    with get_session() as session:
        try:
            invoice = finalize(session, invoice_id, operator=admin.email)
        except InvoiceError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(invoice)
        return _read(invoice)
