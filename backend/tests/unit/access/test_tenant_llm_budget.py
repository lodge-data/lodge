"""Per-tenant monthly LLM USD budget enforcement.

Pins the credits control: a tenant's own budget wins over the deployment
default, spend is summed across the whole tenant (tenant-stamped token_usage),
and the spend gate trips on the tenant budget independent of the per-user cap.

Enforcement lives in backend.core.ops.spend_gate; token_usage keeps the
ledger reads the gate composes. These tests exercise the tenant-budget
policy through the gate because it is the only caller of that policy.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.ops.spend_gate import (
    SpendLimitExceededError,
    assert_within_spend_limits,
)
from backend.core.ops.token_usage import get_monthly_cost_by_tenant
from backend.models.tenants.tenants import Tenant
from backend.models.usage.token_usage import TokenUsage
from backend.modules.tenants.service import create_tenant
from backend.modules.tenants.settings import TenantSettings, update_settings


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


def _spend(session: Session, tenant_id: uuid.UUID, usd: float) -> None:
    session.add(
        TokenUsage(
            tenant_id=tenant_id,
            user_id=None,
            provider="openai",
            model_id="test",
            input_tokens=1,
            output_tokens=1,
            total_cost_usd=usd,
        )
    )
    session.commit()


def _set_budget(session: Session, tenant_id: uuid.UUID, usd: float | None) -> None:
    update_settings(session, tenant_id, settings=TenantSettings(max_monthly_cost_usd=usd))
    session.commit()


@pytest.fixture(autouse=True)
def _reset_global_caps():
    # Isolate from whatever the env/config left on the singleton.
    prev_user = settings.max_monthly_cost_usd_per_user
    prev_tenant = settings.max_monthly_cost_usd_per_tenant
    settings.max_monthly_cost_usd_per_user = 0.0
    settings.max_monthly_cost_usd_per_tenant = 0.0
    yield
    settings.max_monthly_cost_usd_per_user = prev_user
    settings.max_monthly_cost_usd_per_tenant = prev_tenant


def test_tenant_over_budget_raises(db_session: Session) -> None:
    tenant = _tenant(db_session, "over")
    _set_budget(db_session, tenant.id, 10.0)
    _spend(db_session, tenant.id, 12.0)
    with pytest.raises(SpendLimitExceededError, match="tenant LLM budget"):
        assert_within_spend_limits(db_session, tenant_id=tenant.id)


def test_tenant_under_budget_ok(db_session: Session) -> None:
    tenant = _tenant(db_session, "under")
    _set_budget(db_session, tenant.id, 10.0)
    _spend(db_session, tenant.id, 3.0)
    assert_within_spend_limits(db_session, tenant_id=tenant.id)  # no raise


def test_tenant_budget_overrides_deployment_default(db_session: Session) -> None:
    # Deployment default would forbid ($1), but the tenant's own budget ($100)
    # wins, so $5 of spend is allowed.
    settings.max_monthly_cost_usd_per_tenant = 1.0
    tenant = _tenant(db_session, "override")
    _set_budget(db_session, tenant.id, 100.0)
    _spend(db_session, tenant.id, 5.0)
    assert_within_spend_limits(db_session, tenant_id=tenant.id)  # no raise


def test_deployment_default_applies_when_tenant_unset(db_session: Session) -> None:
    settings.max_monthly_cost_usd_per_tenant = 4.0
    tenant = _tenant(db_session, "deployment-default")
    _spend(db_session, tenant.id, 6.0)
    with pytest.raises(SpendLimitExceededError, match="tenant LLM budget"):
        assert_within_spend_limits(db_session, tenant_id=tenant.id)


def test_no_budget_no_enforcement(db_session: Session) -> None:
    tenant = _tenant(db_session, "uncapped")
    _spend(db_session, tenant.id, 999.0)
    assert_within_spend_limits(db_session, tenant_id=tenant.id)  # no cap set -> ok


def test_monthly_cost_by_tenant_sums_all_users(db_session: Session) -> None:
    tenant = _tenant(db_session, "sum")
    _spend(db_session, tenant.id, 2.0)
    _spend(db_session, tenant.id, 3.5)
    assert get_monthly_cost_by_tenant(db_session, tenant.id) == pytest.approx(5.5)
