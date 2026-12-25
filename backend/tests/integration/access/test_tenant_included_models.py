"""Tenant model choice changes the payer, never the model or another tenant's keys."""

import pytest
from sqlmodel import select

from backend.core.llm.config import AgentConfig
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import ai_funding
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.funding_keys import FundingCredential, save_credential

pytestmark = pytest.mark.integration


@pytest.fixture
def funded_tenant(db_session, monkeypatch):
    tenant = Tenant(
        name="Included models",
        slug="included-models",
        settings_json={
            "ai_funding": {
                "included_monthly_usd": 0.1,
                "after_allowance": "customer_key",
                "included_models": [
                    {"provider": "openai", "model": "included-chat"},
                    {"provider": "openai", "model": "included-embedding"},
                ],
            }
        },
    )
    db_session.add(tenant)
    for name, embedding in [
        ("included-chat", False),
        ("other-chat", False),
        ("included-embedding", True),
    ]:
        db_session.add(
            LLMModel(
                provider="openai",
                model_id=name,
                display_name=name,
                supports_embedding=embedding,
                enabled=True,
                input_price_per_1m=1,
                output_price_per_1m=0 if embedding else 2,
            )
        )
    db_session.flush()
    monkeypatch.setattr(
        ai_funding, "platform_credentials", lambda _: ("deployment", "https://api.openai.com/v1")
    )
    monkeypatch.setattr(
        ai_funding,
        "get_tenant_override",
        lambda s, t, k: "customer" if k.endswith("api_key") else None,
    )
    return tenant


def admit(db_session, tenant, model, purpose="chat"):
    return ai_funding.admit_ai_call(
        db_session,
        tenant_id=tenant.id,
        project_id=None,
        agent=AgentConfig(api_key="untrusted", base_url=None, provider="openai", model=model),
        purpose=purpose,
    )


@pytest.mark.parametrize("after", ["customer_key", "pause", "bill"])
def test_other_model_is_customer_paid_even_with_full_allowance(db_session, funded_tenant, after):
    funded_tenant.settings_json = {
        "ai_funding": {**funded_tenant.settings_json["ai_funding"], "after_allowance": after}
    }
    db_session.add(funded_tenant)
    db_session.flush()
    call = admit(db_session, funded_tenant, "other-chat")
    assert (call.payer, call.agent.model, call.agent.api_key) == (
        "customer",
        "other-chat",
        "customer",
    )
    ai_funding.settle_ai_call(db_session, call, {"prompt_tokens": 100000, "completion_tokens": 1})
    assert ai_funding.funding_status(db_session, funded_tenant.id)["remaining_usd"] == 0.1


@pytest.mark.parametrize(
    "model,purpose",
    [
        ("included-chat", "chat"),
        ("included-embedding", "embedding"),
        ("included-embedding", "embedding_batch"),
    ],
)
def test_dedicated_key_then_same_model_customer_key(db_session, funded_tenant, model, purpose):
    save_credential(
        db_session,
        funded_tenant.id,
        FundingCredential(provider="openai", api_key="lodge-tenant-secret"),
        "admin",
    )
    db_session.flush()
    first = admit(db_session, funded_tenant, model, purpose)
    second = admit(db_session, funded_tenant, model, purpose)
    assert (first.payer, first.agent.api_key) == ("lodge", "lodge-tenant-secret")
    assert (second.payer, second.agent.api_key, second.agent.model) == (
        "customer",
        "customer",
        model,
    )
    row = db_session.exec(
        select(TenantConfigOverride).where(TenantConfigOverride.tenant_id == funded_tenant.id)
    ).one()
    assert "lodge-tenant-secret" not in str(row.value)


def test_missing_customer_key_never_falls_back(db_session, funded_tenant, monkeypatch):
    monkeypatch.setattr(ai_funding, "get_tenant_override", lambda *args: None)
    # Refused by name as outside the included list, never re-routed to a covered model.
    with pytest.raises(AdmissionRefused, match=ai_funding.MODEL_NOT_INCLUDED):
        admit(db_session, funded_tenant, "other-chat")
    assert ai_funding.funding_status(db_session, funded_tenant.id)["remaining_usd"] == 0.1


def test_dedicated_keys_are_tenant_scoped_and_hidden_from_self_service(db_session, funded_tenant):
    from backend.core.settings.tenant_store import get_tenant_override, list_tenant_overrides
    from backend.modules.metering.funding_keys import PREFIX, dedicated_credentials

    other = Tenant(name="Other", slug="other-funding-tenant")
    db_session.add(other)
    db_session.flush()
    save_credential(
        db_session,
        funded_tenant.id,
        FundingCredential(provider="openai", api_key="private-key"),
        "admin",
    )
    db_session.flush()
    assert dedicated_credentials(db_session, other.id, "openai") is None
    assert get_tenant_override(db_session, funded_tenant.id, PREFIX + "openai") is None
    assert PREFIX + "openai" not in list_tenant_overrides(db_session, funded_tenant.id)


def test_dedicated_key_available_without_deployment_key(db_session, funded_tenant, monkeypatch):
    from backend.config import settings
    from backend.core.llm.registry_store import resolve_credentials_for_model_id
    from backend.core.middleware.tenant_context import tenant_scope

    monkeypatch.setattr(settings, "provider_openai_api_key", "")
    save_credential(
        db_session,
        funded_tenant.id,
        FundingCredential(provider="openai", api_key="dedicated"),
        "admin",
    )
    db_session.flush()
    with tenant_scope(funded_tenant.id):
        result = resolve_credentials_for_model_id(db_session, "included-chat")
        assert result is not None and result[1] == "dedicated"


@pytest.mark.parametrize(
    "base",
    [
        "https://api.openai.com.evil.test/v1",
        "https://token@api.openai.com/v1",
        "https://api.openai.com/v1?api_key=secret",
    ],
)
def test_funding_key_rejects_unsafe_or_secret_bearing_endpoints(db_session, funded_tenant, base):
    with pytest.raises(ValueError):
        save_credential(
            db_session,
            funded_tenant.id,
            FundingCredential(provider="openai", api_key="test-key", api_base=base),
            "admin",
        )
    assert (
        db_session.exec(
            select(TenantConfigOverride).where(TenantConfigOverride.tenant_id == funded_tenant.id)
        ).first()
        is None
    )
