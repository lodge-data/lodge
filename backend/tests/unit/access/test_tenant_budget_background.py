"""Background enforcement of the per-tenant LLM budget.

The shared ``tenant_over_budget`` primitive (used by both the interactive gate
and the extraction runner's budget breaker) and the runner helper that opens its
own session and fails open on error.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.config import settings
from backend.core.ops.token_usage import (
    tenant_budget_status,
    tenant_over_budget,
)
from backend.models.tenants.tenants import Tenant
from backend.models.usage.token_usage import TokenUsage
from backend.modules.ontology.extraction_batch.runner import _tenant_over_llm_budget
from backend.modules.tenants.service import create_tenant
from backend.modules.tenants.settings import TenantSettings, update_settings


def _tenant(session: Session, slug: str) -> Tenant:
    t = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return t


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


def _budget(session: Session, tenant_id: uuid.UUID, usd: float | None) -> None:
    update_settings(session, tenant_id, settings=TenantSettings(max_monthly_cost_usd=usd))
    session.commit()


def test_over_budget_true_when_spend_exceeds_cap(db_session: Session) -> None:
    settings.max_monthly_cost_usd_per_tenant = 0.0
    t = _tenant(db_session, "bg-over")
    _budget(db_session, t.id, 10.0)
    _spend(db_session, t.id, 11.0)
    over, cost, cap = tenant_budget_status(db_session, t.id)
    assert over is True
    assert cost == 11.0
    assert cap == 10.0
    assert tenant_over_budget(db_session, t.id) is True


def test_under_budget_false(db_session: Session) -> None:
    settings.max_monthly_cost_usd_per_tenant = 0.0
    t = _tenant(db_session, "bg-under")
    _budget(db_session, t.id, 10.0)
    _spend(db_session, t.id, 2.0)
    assert tenant_over_budget(db_session, t.id) is False


def test_uncapped_never_over(db_session: Session) -> None:
    settings.max_monthly_cost_usd_per_tenant = 0.0
    t = _tenant(db_session, "bg-uncapped")
    _spend(db_session, t.id, 9999.0)
    over, cost, cap = tenant_budget_status(db_session, t.id)
    assert over is False
    assert cap == 0.0


def test_runner_helper_reads_via_factory(db_session: Session, session_factory) -> None:
    settings.max_monthly_cost_usd_per_tenant = 0.0
    t = _tenant(db_session, "bg-runner")
    _budget(db_session, t.id, 5.0)
    _spend(db_session, t.id, 6.0)
    assert _tenant_over_llm_budget(session_factory, t.id) is True


def test_runner_helper_fails_open_on_error() -> None:
    # A broken factory must not wedge a running batch -> fail open (False).
    def _boom():
        raise RuntimeError("db down")

    assert _tenant_over_llm_budget(_boom, uuid.uuid4()) is False
