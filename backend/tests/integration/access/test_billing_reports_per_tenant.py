"""K15 per-tenant billing report tests.

Pins that ``generate_billing_report(tenant_id=...)`` filters
to the requested tenant only — so the unified per-tenant
summary view (AdminTenantSummary) gets a clean billing slice
alongside its usage dashboard + quota status.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.enterprise.metering.billing_reports import generate_billing_report
from backend.modules.metering import (
    METRIC_API_CALLS,
    METRIC_LLM_TOKENS_INPUT,
    record_usage,
)
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _make_tenant(session: Session, slug: str):
    t = create_tenant(session, name=f"K15 {slug}", slug=slug)
    session.commit()
    return t


class TestPerTenantFilter:
    def test_filter_yields_only_requested_tenant(self, db_session: Session) -> None:
        a = _make_tenant(db_session, f"k15a-{uuid.uuid4().hex[:6]}")
        b = _make_tenant(db_session, f"k15b-{uuid.uuid4().hex[:6]}")

        record_usage(db_session, tenant_id=a.id, metric=METRIC_API_CALLS, quantity=10)
        record_usage(db_session, tenant_id=a.id, metric=METRIC_LLM_TOKENS_INPUT, quantity=500)
        record_usage(db_session, tenant_id=b.id, metric=METRIC_API_CALLS, quantity=99)
        db_session.commit()

        report = generate_billing_report(db_session, tenant_id=a.id)
        # Every row belongs to tenant A; tenant B's API call usage is excluded.
        assert all(r.tenant_id == a.id for r in report.rows)
        api_call_rows = [r for r in report.rows if r.metric == METRIC_API_CALLS]
        assert len(api_call_rows) == 1
        assert api_call_rows[0].value == 10

    def test_filter_returns_empty_for_silent_tenant(self, db_session: Session) -> None:
        # A tenant with no usage events in the window emits zero rows.
        silent = _make_tenant(db_session, f"k15silent-{uuid.uuid4().hex[:6]}")
        report = generate_billing_report(db_session, tenant_id=silent.id)
        assert report.rows == []

    def test_no_filter_falls_back_to_cross_tenant(self, db_session: Session) -> None:
        a = _make_tenant(db_session, f"k15c-{uuid.uuid4().hex[:6]}")
        b = _make_tenant(db_session, f"k15d-{uuid.uuid4().hex[:6]}")
        record_usage(db_session, tenant_id=a.id, metric=METRIC_API_CALLS, quantity=1)
        record_usage(db_session, tenant_id=b.id, metric=METRIC_API_CALLS, quantity=2)
        db_session.commit()

        report = generate_billing_report(db_session)
        tenant_ids = {r.tenant_id for r in report.rows}
        assert a.id in tenant_ids
        assert b.id in tenant_ids
