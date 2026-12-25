"""AI credits let a tenant with no keys of its own use all of Lodge on one model.

A grant pins every workload (chat, the preferred Codex path the judge and
research use, vision) to the granted model, covers the deployment embedding
model, runs on Lodge's platform keys, and pauses once the monthly amount is
spent. Revoking returns the tenant to its own keys.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import nullcontext

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.llm.config import AgentConfig
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.ai_credits import (
    CreditGrantError,
    build_credit_policy,
    credit_models,
    revoked_credit_policy,
)
from backend.modules.metering.ai_funding import AI_COST, admit_ai_call, settle_ai_call
from backend.modules.metering.customer_ai import AINotConfiguredError, clear_customer_only_cache
from backend.modules.metering.policy import AIFundingPolicy
from backend.modules.tenants.settings import parse_settings, update_settings

pytestmark = pytest.mark.integration

AZURE_KEY = "azure-platform-key"
AZURE_BASE = "https://lodge-credits-test.openai.azure.com/openai/v1"
CHAT = ("azure_openai", "credits-terra-test")
EMBEDDING = ("openai", "credits-embedding-test")


@pytest.fixture
def shared_sessions(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(db_session_module, "_session_factory", lambda: nullcontext(db_session))
    monkeypatch.setattr(
        db_session_module, "_control_session_factory", lambda: nullcontext(db_session)
    )
    return db_session


@pytest.fixture(autouse=True)
def _platform(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "provider_azure_openai_api_key", AZURE_KEY)
    monkeypatch.setattr(settings, "provider_azure_openai_api_base", AZURE_BASE)
    monkeypatch.setattr(settings, "provider_openai_api_key", "openai-platform-key")
    monkeypatch.setattr(settings, "openai_embedding_model", f"{EMBEDDING[0]}:{EMBEDDING[1]}")
    clear_customer_only_cache()
    yield
    clear_customer_only_cache()


def _model(session: Session, provider: str, model_id: str, **fields: object) -> LLMModel:
    row = session.exec(
        select(LLMModel).where(LLMModel.provider == provider, LLMModel.model_id == model_id)
    ).first()
    if row is None:
        row = LLMModel(provider=provider, model_id=model_id, display_name=model_id)
    row.enabled = True
    row.input_price_per_1m = 1.0
    row.output_price_per_1m = 5.0
    for name, value in fields.items():
        setattr(row, name, value)
    session.add(row)
    session.flush()
    return row


@pytest.fixture
def catalog(shared_sessions: Session) -> None:
    _model(shared_sessions, *CHAT, supports_tools=True, supports_vision=True)
    _model(
        shared_sessions,
        *EMBEDDING,
        supports_embedding=True,
        embedding_dimensions=1536,
        output_price_per_1m=0.0,
    )


def _tenant(session: Session, funding: dict | None) -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    tenant = Tenant(
        name=f"Credits {suffix}",
        slug=f"credits-{suffix}",
        settings_json={"ai_funding": funding} if funding is not None else {},
    )
    session.add(tenant)
    session.flush()
    return tenant


def _grant(session: Session, tenant: Tenant, monthly_usd: float = 25.0) -> AIFundingPolicy:
    current = parse_settings(tenant.settings_json).ai_funding
    policy = build_credit_policy(
        session,
        tenant.id,
        provider=CHAT[0],
        model=CHAT[1],
        monthly_usd=monthly_usd,
        current=current,
    )
    update_settings(
        session,
        tenant.id,
        settings=parse_settings(tenant.settings_json).model_copy(update={"ai_funding": policy}),
    )
    return policy


SELF_SERVE = {"mode": "customer_only", "included_monthly_usd": 0, "included_models": []}


@pytest.mark.usefixtures("catalog")
def test_grant_on_a_self_serve_tenant_runs_every_workload_on_lodge_keys(
    shared_sessions: Session,
) -> None:
    from backend.core.llm.dispatch import (
        get_active_agent,
        get_active_embedder,
        get_preferred_codex_agent,
        get_preferred_codex_vision_agent,
    )

    tenant = _tenant(shared_sessions, SELF_SERVE)
    policy = _grant(shared_sessions, tenant)

    assert policy.mode == "funded"
    assert policy.after_allowance == "pause"
    assert [(m.provider, m.model) for m in policy.included_models or []] == [CHAT, EMBEDDING]
    with tenant_scope(tenant.id):
        for resolve in (
            get_active_agent,
            get_preferred_codex_agent,
            get_preferred_codex_vision_agent,
        ):
            agent = resolve(shared_sessions)
            assert (agent.provider, agent.model) == CHAT
            assert agent.api_key == AZURE_KEY
            assert agent.base_url == AZURE_BASE
        embedder = get_active_embedder(shared_sessions)
        assert (embedder.provider, embedder.model) == EMBEDDING
    chat = admit_ai_call(
        shared_sessions,
        tenant_id=tenant.id,
        project_id=None,
        agent=AgentConfig(api_key="", base_url=None, model=CHAT[1], provider=CHAT[0]),
        requires_tools=True,
    )
    embed = admit_ai_call(
        shared_sessions,
        tenant_id=tenant.id,
        project_id=None,
        agent=AgentConfig(api_key="", base_url=None, model=EMBEDDING[1], provider=EMBEDDING[0]),
        purpose="embedding",
    )
    assert chat is not None and chat.payer == "lodge" and chat.agent.api_key == AZURE_KEY
    assert embed is not None and embed.payer == "lodge"


@pytest.mark.usefixtures("catalog")
def test_spent_credits_pause_instead_of_reaching_for_a_tenant_key(
    shared_sessions: Session,
) -> None:
    tenant = _tenant(shared_sessions, SELF_SERVE)
    _grant(shared_sessions, tenant, monthly_usd=0.01)
    agent = AgentConfig(api_key="", base_url=None, model=CHAT[1], provider=CHAT[0])
    call = admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=agent)
    assert call is not None
    settle_ai_call(
        shared_sessions, call, {"prompt_tokens": 1_000_000, "completion_tokens": 1_000_000}
    )
    with pytest.raises(AdmissionRefused):
        admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=agent)


@pytest.mark.usefixtures("catalog")
def test_revoking_returns_the_tenant_to_its_own_keys(shared_sessions: Session) -> None:
    from backend.core.llm.dispatch import get_active_agent

    tenant = _tenant(shared_sessions, SELF_SERVE)
    _grant(shared_sessions, tenant)
    update_settings(
        shared_sessions,
        tenant.id,
        settings=parse_settings(tenant.settings_json).model_copy(
            update={"ai_funding": revoked_credit_policy()}
        ),
    )
    with tenant_scope(tenant.id), pytest.raises(AINotConfiguredError):
        get_active_agent(shared_sessions)


@pytest.mark.usefixtures("catalog")
def test_grant_refuses_a_tenant_whose_documents_use_its_own_embedding_model(
    shared_sessions: Session,
) -> None:
    tenant = _tenant(shared_sessions, SELF_SERVE)
    shared_sessions.add(
        UsageAdmission(
            tenant_id=tenant.id,
            metric=AI_COST,
            operation_id=uuid.uuid4(),
            reserved=1,
            status="completed",
            payer="customer",
            details={"purpose": "embedding"},
        )
    )
    shared_sessions.flush()
    with pytest.raises(CreditGrantError, match="embedded documents"):
        _grant(shared_sessions, tenant)


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"supports_vision": False}, "tools and images"),
        ({"supports_tools": False}, "tools and images"),
        ({"output_price_per_1m": None}, "prices"),
        ({"enabled": False}, "not available"),
    ],
)
def test_grant_refuses_a_model_that_cannot_carry_every_workload(
    shared_sessions: Session, change: dict, message: str
) -> None:
    _model(shared_sessions, *CHAT, **{"supports_tools": True, "supports_vision": True, **change})
    tenant = _tenant(shared_sessions, SELF_SERVE)
    with pytest.raises(CreditGrantError, match=message):
        _grant(shared_sessions, tenant)
    assert CHAT not in {
        (m["provider"], m["model"])
        for m in credit_models(shared_sessions.exec(select(LLMModel)).all())
    }


@pytest.mark.usefixtures("catalog")
def test_grant_refuses_a_provider_lodge_has_no_key_for(
    shared_sessions: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "provider_azure_openai_api_key", "")
    tenant = _tenant(shared_sessions, SELF_SERVE)
    with pytest.raises(CreditGrantError, match="no API key"):
        _grant(shared_sessions, tenant)


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize("amount", [0, -5, 10_000.01])
def test_grant_refuses_an_amount_out_of_range(shared_sessions: Session, amount: float) -> None:
    tenant = _tenant(shared_sessions, None)
    with pytest.raises(CreditGrantError, match="Monthly credits"):
        _grant(shared_sessions, tenant, monthly_usd=amount)


def test_pinned_model_must_be_included_and_funded() -> None:
    pin = {"provider": CHAT[0], "model": CHAT[1]}
    with pytest.raises(ValueError, match="one of the included models"):
        AIFundingPolicy(included_monthly_usd=5, included_models=[], agent_model=pin)
    with pytest.raises(ValueError, match="Customer-only"):
        AIFundingPolicy(
            mode="customer_only", included_monthly_usd=0, included_models=[], agent_model=pin
        )


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize(
    "state,card", [("past_due", "fp"), ("restricted", "fp"), ("canceled", "fp"), ("active", None)]
)
def test_self_serve_grant_needs_live_billing_and_card(shared_sessions: Session, state, card):
    tenant = _tenant(shared_sessions, SELF_SERVE)
    _grant(shared_sessions, tenant, monthly_usd=5)
    tenant.plan = "starter"
    tenant.billing_state = state
    tenant.card_fingerprint = card
    shared_sessions.flush()
    agent = AgentConfig(api_key="", base_url=None, model=CHAT[1], provider=CHAT[0])
    with pytest.raises(AdmissionRefused, match="inactive_subscription"):
        admit_ai_call(shared_sessions, tenant_id=tenant.id, project_id=None, agent=agent)
