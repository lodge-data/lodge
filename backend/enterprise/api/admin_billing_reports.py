"""Admin cross-tenant billing reports endpoint.

Two response shapes share the same aggregator:

- ``GET /api/admin/billing-reports?since=&until=`` returns JSON
  for programmatic consumers (admin UIs, internal tooling).
- ``?format=csv`` returns ``text/csv`` for accountants /
  spreadsheet workflows. The CSV column order is pinned so a
  spreadsheet template targeting earlier exports keeps working.

Window defaults: start of current UTC month → now. Operators
who run end-of-month reconciliation pass the previous month's
boundaries explicitly.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.enterprise.api._caller_tenant import caller_tenant_id
from backend.enterprise.entitlements import require_enterprise_admin_entitlement
from backend.enterprise.metering.billing_reports import (
    BillingReportRow,
    generate_billing_report,
    report_to_csv,
)

logger = logging.getLogger(__name__)

# Enterprise-plan gate: every route in this router 403s on a
# Business deployment (see backend.enterprise.entitlements).
router = APIRouter(
    prefix="/admin/billing-reports",
    tags=["admin", "metering"],
    dependencies=[Depends(require_enterprise_admin_entitlement)],
)


class BillingReportRowRead(BaseModel):
    tenant_id: uuid.UUID
    tenant_name: str
    tenant_slug: str
    metric: str
    kind: str
    value: int
    period_start: datetime
    period_end: datetime

    @classmethod
    def from_dataclass(cls, r: BillingReportRow) -> "BillingReportRowRead":
        return cls(
            tenant_id=r.tenant_id,
            tenant_name=r.tenant_name,
            tenant_slug=r.tenant_slug,
            metric=r.metric,
            kind=r.kind,
            value=r.value,
            period_start=r.period_start,
            period_end=r.period_end,
        )


class BillingReportRead(BaseModel):
    period_start: datetime
    period_end: datetime
    row_count: int
    rows: list[BillingReportRowRead]


def _render_report(
    since: Optional[datetime],
    until: Optional[datetime],
    tenant_id: Optional[uuid.UUID],
    format: str,
):
    from fastapi import HTTPException
    from fastapi import status as http_status

    if format not in ("json", "csv"):
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"unknown format {format!r}; must be 'json' or 'csv'",
        )

    # Reject definitively-invalid windows at the HTTP boundary
    # rather than silently returning 200 + 0 rows (which a caller
    # can't distinguish from a legitimate "no usage" result).
    # The aggregator also handles this case for direct callers,
    # but the endpoint surface must be unambiguous.
    if since is not None and until is not None and until <= since:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="'until' must be strictly after 'since'",
        )

    with get_session() as session:
        report = generate_billing_report(session, since=since, until=until, tenant_id=tenant_id)

    if format == "csv":
        body = report_to_csv(report)
        filename = (
            f"billing-report-"
            f"{report.period_start.strftime('%Y%m%d')}-"
            f"{report.period_end.strftime('%Y%m%d')}.csv"
        )
        return Response(
            content=body,
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    return BillingReportRead(
        period_start=report.period_start,
        period_end=report.period_end,
        row_count=len(report.rows),
        rows=[BillingReportRowRead.from_dataclass(r) for r in report.rows],
    )


_SINCE_QUERY = Query(
    default=None,
    description=(
        "Window start (inclusive). Defaults to the start of "
        "the current UTC month. Naive timestamps coerce to UTC."
    ),
)
_UNTIL_QUERY = Query(
    default=None,
    description="Window end (exclusive). Defaults to now. Naive timestamps coerce to UTC.",
)
_FORMAT_QUERY = Query(
    default="json",
    description="Response format: 'json' (default) or 'csv'.",
)


@router.get("/self")
def get_own_billing_report(
    since: Optional[datetime] = _SINCE_QUERY,
    until: Optional[datetime] = _UNTIL_QUERY,
    format: str = _FORMAT_QUERY,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
):
    """Billing report for the caller's own tenant only. Takes no tenant
    parameter; 400 when the session has no tenant."""
    return _render_report(since, until, caller_tenant_id(user), format)


@router.get("")
def get_billing_report(
    since: Optional[datetime] = _SINCE_QUERY,
    until: Optional[datetime] = _UNTIL_QUERY,
    tenant_id: Optional[uuid.UUID] = Query(
        default=None,
        description=(
            "Filter the report to a single tenant. Used by the "
            "per-tenant summary UI to surface the billing slice "
            "alongside the usage dashboard + quota status. Omit for "
            "the cross-tenant report."
        ),
    ),
    format: str = _FORMAT_QUERY,
    _user: AuthUser = Depends(require_system_admin),
):
    """Cross-tenant billing report.

    Counter metrics aggregate via SUM over the window; gauge
    metrics report the latest sample within the window per
    tenant. Tenants with no events in the window do NOT emit
    rows — the report is consumption-shaped, not enumeration-
    shaped (the per-tenant usage dashboard handles the "every
    tenant × every metric" grid view).
    """
    return _render_report(since, until, tenant_id, format)
