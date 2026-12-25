"""Which chat models an organization can run, and what a refused one is told."""

from contextlib import contextmanager

import pytest

from backend.core.llm import dispatch, funded_client
from backend.core.llm.config import AgentConfig
from backend.core.llm.providers import PROVIDERS
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import ai_funding
from backend.modules.metering.ai_funding import (
    FUNDING_INCLUDED,
    FUNDING_OWN_KEY,
    FUNDING_UNAVAILABLE,
    ChatFunding,
)
from backend.modules.metering.customer_ai import AI_NOT_CONFIGURED, AINotConfiguredError

pytestmark = pytest.mark.integration

COVERED = [
    {"provider": "openai", "model": "covered-chat"},
    {"provider": "openai", "model": "covered-embedding"},
]


def _policy(**overrides):
    return {
        "ai_funding": {
            "included_monthly_usd": 15.0,
            "after_allowance": "customer_key",
            "included_models": COVERED,
            **overrides,
        }
    }


@pytest.fixture
def org(db_session, monkeypatch):
    tenant = Tenant(name="Bookkeeping like", slug="bookkeeping-like", settings_json=_policy())
    db_session.add(tenant)
    for provider, model_id, name, embedding in [
        ("openai", "covered-chat", "Covered Chat", False),
        ("openai", "covered-embedding", "Covered Embedding", True),
        ("azure_openai", "other-chat", "Other Chat (Azure)", False),
    ]:
        db_session.add(
            LLMModel(
                provider=provider,
                model_id=model_id,
                display_name=name,
                supports_embedding=embedding,
                supports_tools=not embedding,
                enabled=True,
                input_price_per_1m=1,
                output_price_per_1m=0 if embedding else 2,
            )
        )
    db_session.flush()
    monkeypatch.setattr(
        ai_funding, "platform_credentials", lambda _: ("deployment", "https://api.openai.com/v1")
    )
    keys: dict[str, str] = {}
    monkeypatch.setattr(ai_funding, "get_tenant_override", lambda s, t, k: keys.get(k))
    return tenant, keys


def _funding(db_session, tenant, provider, model_id):
    return ChatFunding(db_session, tenant.id).of(provider, model_id)


def test_covered_model_is_included_and_an_uncovered_one_needs_a_key(db_session, org):
    tenant, keys = org
    assert _funding(db_session, tenant, "openai", "covered-chat") == FUNDING_INCLUDED
    assert _funding(db_session, tenant, "azure_openai", "other-chat") == FUNDING_UNAVAILABLE
    keys[PROVIDERS["azure_openai"].api_key_setting] = "tenant-key"
    assert _funding(db_session, tenant, "azure_openai", "other-chat") == FUNDING_OWN_KEY


def test_a_covered_model_lodge_has_no_key_for_is_unavailable(db_session, org, monkeypatch):
    tenant, _ = org
    monkeypatch.setattr(ai_funding, "platform_credentials", lambda _: (None, None))
    assert _funding(db_session, tenant, "openai", "covered-chat") == FUNDING_UNAVAILABLE


def test_a_used_up_allowance_moves_covered_models_to_the_own_key_or_pauses_them(
    db_session, org, monkeypatch
):
    tenant, keys = org
    used_up = ai_funding.microusd(15.0)
    monkeypatch.setattr(ai_funding, "_included_usage", lambda *_: (used_up, 0))
    assert _funding(db_session, tenant, "openai", "covered-chat") == FUNDING_UNAVAILABLE
    keys[PROVIDERS["openai"].api_key_setting] = "tenant-key"
    assert _funding(db_session, tenant, "openai", "covered-chat") == FUNDING_OWN_KEY

    tenant.settings_json = _policy(after_allowance="pause")
    db_session.add(tenant)
    db_session.flush()
    assert _funding(db_session, tenant, "openai", "covered-chat") == FUNDING_UNAVAILABLE

    tenant.settings_json = _policy(after_allowance="bill")
    db_session.add(tenant)
    db_session.flush()
    assert _funding(db_session, tenant, "openai", "covered-chat") == FUNDING_INCLUDED


def test_an_organization_without_a_policy_runs_every_model_on_the_deployment(db_session, org):
    tenant, _ = org
    tenant.settings_json = {}
    db_session.add(tenant)
    db_session.flush()
    assert _funding(db_session, tenant, "azure_openai", "other-chat") == FUNDING_INCLUDED


def test_the_refusal_names_the_model_the_reason_and_the_covered_models(db_session, org):
    tenant, _ = org
    message = ChatFunding(db_session, tenant.id).uncovered_message("azure_openai", "other-chat")
    assert message == (
        "Other Chat (Azure) is not covered by this organization's Lodge AI credits, and no "
        "Azure OpenAI key is connected. Switch to Covered Chat in the model picker, or connect "
        "your own Azure OpenAI key in AI settings."
    )


def test_the_active_agent_falls_back_to_a_covered_model(db_session, org, monkeypatch):
    tenant, _ = org
    from backend.core.middleware import tenant_context

    uncovered = AgentConfig(api_key="k", base_url=None, provider="azure_openai", model="other-chat")
    monkeypatch.setattr(dispatch, "_configured_agent", lambda _session: uncovered)
    monkeypatch.setattr(tenant_context, "get_tenant_id", lambda: tenant.id)
    monkeypatch.setattr(dispatch, "model_is_available", lambda _row: True)
    monkeypatch.setattr(dispatch, "provider_credentials", lambda *_: ("deployment", None))

    agent = dispatch.get_active_agent(db_session, enforce_spend_limits=False)

    assert (agent.provider, agent.model) == ("openai", "covered-chat")


def test_admission_refuses_an_uncovered_model_as_fixable_with_that_message(
    db_session, org, monkeypatch
):
    tenant, _ = org

    @contextmanager
    def same_session():
        yield db_session

    monkeypatch.setattr(funded_client, "get_control_session", same_session)
    monkeypatch.setattr(funded_client, "get_tenant_id", lambda: tenant.id)
    monkeypatch.setattr(funded_client, "get_project_id", lambda: None)
    agent = AgentConfig(api_key="", base_url=None, provider="azure_openai", model="other-chat")

    with pytest.raises(AINotConfiguredError) as refused:
        funded_client.admit(agent)

    assert refused.value.code == AI_NOT_CONFIGURED
    assert refused.value.detail.startswith(
        "Other Chat (Azure) is not covered by this organization's Lodge AI credits"
    )
    assert "Covered Chat" in refused.value.detail
