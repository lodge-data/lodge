"""The entry gate on LLM credential resolution.

Resolving a client is the one step every LLM path must take before it can
spend, so the gate lives there rather than on a hand-maintained list of
call sites. These tests pin both halves of that decision: resolvers that
precede a real call refuse when the payer is over budget, and the
configuration probes that merely ask "is a model set up?" still answer.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.llm.dispatch import (
    get_active_agent,
    has_active_agent,
    has_preferred_codex_agent,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.spend_gate import SpendLimitExceededError
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.models.usage.token_usage import TokenUsage
from backend.modules.tenants.service import create_tenant
from backend.modules.tenants.settings import TenantSettings, update_settings

pytestmark = pytest.mark.unit


@pytest.fixture
def codex_model(db_session: Session, monkeypatch) -> Iterator[LLMModel]:
    """A configured, usable agent model, so nothing fails for lack of one."""
    import backend.core.llm.chatgpt_codex as chatgpt_codex

    # Only a system administrator may use the Codex login.
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)
    row = LLMModel(
        provider="chatgpt_codex",
        model_id="gpt-5.3-codex",
        display_name="gpt-5.3-codex",
        supports_tools=True,
        client_type="chatgpt_codex",
        enabled=True,
    )
    db_session.add(row)
    db_session.commit()
    with principal_scope(AccessPrincipal("user", "operator", system_admin=True)):
        yield row


@pytest.fixture
def exhausted_tenant(db_session: Session) -> Tenant:
    tenant = create_tenant(db_session, name="Exhausted", slug="dispatch-exhausted")
    db_session.commit()
    update_settings(db_session, tenant.id, settings=TenantSettings(max_monthly_cost_usd=1.0))
    db_session.add(
        TokenUsage(
            tenant_id=tenant.id,
            user_id=None,
            provider="openai",
            model_id="test",
            input_tokens=1,
            output_tokens=1,
            total_cost_usd=50.0,
        )
    )
    db_session.commit()
    return tenant


@pytest.fixture(autouse=True)
def _isolate_caps():
    prev_user = settings.max_monthly_cost_usd_per_user
    prev_tenant = settings.max_monthly_cost_usd_per_tenant
    settings.max_monthly_cost_usd_per_user = 0.0
    settings.max_monthly_cost_usd_per_tenant = 0.0
    yield
    settings.max_monthly_cost_usd_per_user = prev_user
    settings.max_monthly_cost_usd_per_tenant = prev_tenant


def test_over_budget_tenant_cannot_resolve_an_agent(
    db_session: Session, codex_model: LLMModel, exhausted_tenant: Tenant
) -> None:
    """The model is configured and usable; only the budget stops it."""
    with tenant_scope(exhausted_tenant.id):
        with pytest.raises(SpendLimitExceededError):
            get_active_agent(db_session)


def test_under_budget_tenant_resolves_normally(db_session: Session, codex_model: LLMModel) -> None:
    tenant = create_tenant(db_session, name="Solvent", slug="dispatch-solvent")
    db_session.commit()
    update_settings(db_session, tenant.id, settings=TenantSettings(max_monthly_cost_usd=100.0))
    db_session.commit()

    with tenant_scope(tenant.id):
        agent = get_active_agent(db_session)

    assert agent.model == "gpt-5.3-codex"


def test_explicit_opt_out_resolves_while_over_budget(
    db_session: Session, codex_model: LLMModel, exhausted_tenant: Tenant
) -> None:
    with tenant_scope(exhausted_tenant.id):
        agent = get_active_agent(db_session, enforce_spend_limits=False)

    assert agent.model == "gpt-5.3-codex"


def test_configuration_probes_still_answer_while_over_budget(
    db_session: Session, codex_model: LLMModel, exhausted_tenant: Tenant
) -> None:
    """A probe asks "is a model set up?", not "may I spend?".

    Reporting False here would send callers down a "no model configured"
    branch and misreport a billing state as a configuration gap.
    """
    with tenant_scope(exhausted_tenant.id):
        assert has_active_agent(db_session) is True
        assert has_preferred_codex_agent(db_session) is True


def test_refusal_is_not_caught_by_the_unconfigured_handler(
    db_session: Session, codex_model: LLMModel, exhausted_tenant: Tenant
) -> None:
    """The trap this design exists to avoid.

    Call sites wrap ``get_active_agent`` in ``except RuntimeError`` to
    mean "no model configured". A spend refusal must travel straight
    through that handler rather than being reported as a config gap.
    """
    with tenant_scope(exhausted_tenant.id):
        with pytest.raises(SpendLimitExceededError):
            try:
                get_active_agent(db_session)
            except RuntimeError as exc:  # pragma: no cover - must not catch
                pytest.fail(f"spend refusal was swallowed as a config error: {exc}")
