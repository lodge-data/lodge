"""Included AI admission preserves spend, payer identity, and tenant credentials."""

import uuid

import pytest
from sqlmodel import select

from backend.core.llm.config import AgentConfig
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.ai_funding import admit_ai_call, funding_status, settle_ai_call

pytestmark = pytest.mark.integration


def test_enabling_included_ai_keeps_prior_monthly_platform_spend(db_session):
    from datetime import timedelta

    from backend.models.usage.token_usage import TokenUsage
    from backend.modules.metering.ai_funding import month_start

    tenant = Tenant(
        name="Existing spend",
        slug="existing-spend",
        settings_json={
            "ai_funding": {"included_monthly_usd": 0.1},
        },
    )
    db_session.add(tenant)
    db_session.flush()
    for payer, cost, created_at in (
        ("lodge", 0.1, month_start()),
        ("lodge", 100, month_start() - timedelta(days=1)),
        ("customer", 100, month_start()),
    ):
        db_session.add(
            TokenUsage(
                tenant_id=tenant.id,
                provider="openai",
                model_id="historical",
                payer=payer,
                total_cost_usd=cost,
                created_at=created_at,
            )
        )
    db_session.flush()
    status = funding_status(db_session, tenant.id)
    assert status["consumed_usd"] == 0.1
    assert status["remaining_usd"] == 0
    with pytest.raises(AdmissionRefused, match="allowance_exhausted"):
        admit_ai_call(
            db_session,
            tenant_id=tenant.id,
            project_id=None,
            agent=AgentConfig(
                api_key="unused", base_url=None, provider="openai", model="historical"
            ),
        )
    tenant.deleted_at = month_start()
    tenant.status = "deleted"
    db_session.add(tenant)
    db_session.flush()
    assert funding_status(db_session, tenant.id)["consumed_usd"] == 0.1
    with pytest.raises(AdmissionRefused, match="tenant_unavailable"):
        admit_ai_call(
            db_session,
            tenant_id=tenant.id,
            project_id=None,
            agent=AgentConfig(
                api_key="unused", base_url=None, provider="openai", model="historical"
            ),
        )


@pytest.mark.parametrize("included_usd", [0.1, 0.05])
def test_funding_switches_payer_and_never_uses_platform_key_for_customer(
    db_session, monkeypatch, included_usd, admin_user
):
    from backend.modules.metering import ai_funding

    tenant = Tenant(
        name="Funding test",
        slug="funding-test",
        settings_json={
            "ai_funding": {
                "included_monthly_usd": included_usd,
                "after_allowance": "customer_key",
                "customer_provider": "openai",
                "customer_model": "funding-test-model",
            }
        },
    )
    model = LLMModel(
        provider="openai",
        model_id="funding-test-model",
        display_name="Test",
        enabled=True,
        supports_tools=False,
        input_price_per_1m=1,
        output_price_per_1m=2,
    )
    db_session.add(tenant)
    db_session.add(model)
    db_session.flush()
    monkeypatch.setattr(
        ai_funding, "platform_credentials", lambda _: ("platform", "https://api.openai.com/v1")
    )
    monkeypatch.setattr(
        ai_funding,
        "get_tenant_override",
        lambda s, t, k: "customer" if k.endswith("api_key") else None,
    )
    agent = AgentConfig(
        api_key="unused",
        base_url=None,
        model=model.model_id,
        provider="openai",
        user_id=admin_user.id,
        conversation_id=uuid.uuid4(),
    )
    with pytest.raises(AdmissionRefused, match="funded_model_unavailable"):
        admit_ai_call(
            db_session, tenant_id=tenant.id, project_id=None, agent=agent, requires_tools=True
        )
    first = admit_ai_call(db_session, tenant_id=tenant.id, project_id=None, agent=agent)
    assert first.payer == "lodge" and first.agent.api_key == "platform"
    second = admit_ai_call(db_session, tenant_id=tenant.id, project_id=None, agent=agent)
    assert second.payer == "customer" and second.agent.api_key == "customer"
    settle_ai_call(db_session, first, {"prompt_tokens": 200_000, "completion_tokens": 1})
    assert funding_status(db_session, tenant.id)["consumed_usd"] == 0.200002
    from backend.config import settings
    from backend.core.ops.spend_gate import SpendLimitExceededError
    from backend.models.usage.token_usage import TokenUsage

    token_row = db_session.exec(
        select(TokenUsage).where(TokenUsage.admission_id == first.admission_id)
    ).one()
    assert token_row.user_id == admin_user.id
    assert token_row.conversation_id == agent.conversation_id
    monkeypatch.setattr(settings, "max_monthly_cost_usd_per_user", 0.1)
    with pytest.raises(SpendLimitExceededError):
        admit_ai_call(db_session, tenant_id=tenant.id, project_id=None, agent=agent)
    monkeypatch.setattr(settings, "max_monthly_cost_usd_per_user", 0)
    monkeypatch.setattr(ai_funding, "get_tenant_override", lambda *args: None)
    with pytest.raises(AdmissionRefused, match="payer_credentials_unavailable"):
        admit_ai_call(db_session, tenant_id=tenant.id, project_id=None, agent=agent)


def test_rejected_and_counted_calls_release_their_reservations(db_session, monkeypatch):
    """A refused request and a counted embedding settle; only unknowns stay pending."""
    import httpx

    from backend.core.llm.funded_client import refusal_usage
    from backend.models.usage.admissions import UsageAdmission
    from backend.modules.metering import ai_funding

    tenant = Tenant(
        name="Settlement",
        slug="settlement-release",
        settings_json={"ai_funding": {"included_monthly_usd": 0.3}},
    )
    embedding = LLMModel(
        provider="google_ai_studio",
        model_id="settlement-embedding",
        display_name="Embedding",
        enabled=True,
        supports_embedding=True,
        input_price_per_1m=0.15,
    )
    chat = LLMModel(
        provider="openai",
        model_id="settlement-chat",
        display_name="Chat",
        enabled=True,
        input_price_per_1m=1,
        output_price_per_1m=2,
    )
    db_session.add_all([tenant, embedding, chat])
    db_session.flush()
    monkeypatch.setattr(
        ai_funding, "funding_credentials", lambda *_: ("platform", "https://example.test")
    )

    def admit(model, purpose):
        agent = AgentConfig(
            api_key="unused", base_url=None, provider=model.provider, model=model.model_id
        )
        return admit_ai_call(
            db_session, tenant_id=tenant.id, project_id=None, agent=agent, purpose=purpose
        )

    rejected = admit(chat, "chat")
    counted = admit(embedding, "embedding")
    unknown = admit(chat, "chat")
    assert funding_status(db_session, tenant.id)["pending_usd"] == pytest.approx(0.3)

    request = httpx.Request("POST", "https://example.test")
    refused = httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(400, request=request)
    )
    settle_ai_call(db_session, rejected, refusal_usage(refused), failed=True)
    settle_ai_call(
        db_session,
        counted,
        {"input_tokens": 1000, "output_tokens": 0, "provider_usage": {"countTokens": {}}},
    )
    settle_ai_call(db_session, unknown, None, failed=True)

    rows = {
        row.id: row
        for row in db_session.exec(
            select(UsageAdmission).where(UsageAdmission.tenant_id == tenant.id)
        )
    }
    assert (rows[rejected.admission_id].status, rows[rejected.admission_id].actual) == (
        "failed",
        0,
    )
    assert (rows[counted.admission_id].status, rows[counted.admission_id].actual) == (
        "completed",
        150,
    )
    assert rows[unknown.admission_id].status == "uncertain"
    status = funding_status(db_session, tenant.id)
    assert status["pending_usd"] == pytest.approx(0.1)
    assert status["consumed_usd"] == pytest.approx(0.00015)
