"""The funding setup is sysadmin-only and never returns provider secrets."""

from sqlmodel import select

from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride
from backend.models.tenants.tenants import Tenant


def test_funding_setup_and_secret_isolation(admin_client, db_session):
    tenant = Tenant(name="AI setup", slug="ai-setup", settings_json={"max_projects": 7})
    db_session.add(tenant)
    db_session.add(
        LLMModel(
            provider="openai",
            model_id="setup-model",
            display_name="Setup model",
            enabled=True,
            input_price_per_1m=1,
            output_price_per_1m=2,
        )
    )
    db_session.commit()
    url = f"/api/admin/tenants/{tenant.id}/ai-funding"
    body = {
        "policy": {
            "included_monthly_usd": 20,
            "after_allowance": "customer_key",
            "included_models": [{"provider": "openai", "model": "setup-model"}],
        },
        "credentials": [{"provider": "openai", "api_key": "secret-funding-key"}],
    }
    response = admin_client.put(url, json=body)
    assert response.status_code == 200, response.text
    assert "secret-funding-key" not in response.text
    assert response.json()["credentials"]["openai"]["configured"]
    assert admin_client.get(url).json()["policy"]["included_monthly_usd"] == 20
    db_session.refresh(tenant)
    assert tenant.settings_json["max_projects"] == 7
    row = db_session.exec(
        select(TenantConfigOverride).where(TenantConfigOverride.tenant_id == tenant.id)
    ).one()
    assert "secret-funding-key" not in str(row.value)
    # Even the generic sysadmin config route cannot mutate the protected key.
    response = admin_client.put(
        f"/api/admin/tenants/{tenant.id}/config/{row.key}", json={"value": "replace"}
    )
    assert response.status_code == 400
    # Invalid subsequent input rolls back both credential and policy changes.
    bad = {
        **body,
        "credentials": [
            {"provider": "openai", "api_key": "replacement"},
            {"provider": "custom", "api_key": "bad", "api_base": "http://127.0.0.1"},
        ],
    }
    assert admin_client.put(url, json=bad).status_code == 422
    from backend.modules.metering.funding_keys import dedicated_credentials

    db_session.expire_all()
    assert dedicated_credentials(db_session, tenant.id, "openai")[0] == "secret-funding-key"
    body["credentials"] = [{"provider": "openai", "api_key": None}]
    assert admin_client.put(url, json=body).status_code == 200
    body["credentials"] = [{"provider": "openai", "use_deployment_default": True}]
    assert admin_client.put(url, json=body).json()["credentials"] == {}


def test_funding_setup_denies_non_admin(user_client):
    url = "/api/admin/tenants/00000000-0000-4000-8000-000000000001/ai-funding"
    assert user_client.get(url).status_code == 403
    assert (
        user_client.put(
            url, json={"policy": {"included_monthly_usd": 10, "included_models": []}}
        ).status_code
        == 403
    )


def test_funding_setup_denies_tenant_administrator(admin_client, admin_user, db_session):
    tenant = Tenant(name="Customer admin", slug="customer-admin")
    db_session.add(tenant)
    db_session.flush()
    admin_user.tenant_id = tenant.id
    db_session.add(admin_user)
    db_session.commit()
    url = f"/api/admin/tenants/{tenant.id}/ai-funding"
    assert admin_client.get(url).status_code == 403
    assert (
        admin_client.put(
            url, json={"policy": {"included_monthly_usd": 10, "included_models": []}}
        ).status_code
        == 403
    )


def _credit_catalog(db_session, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "provider_azure_openai_api_key", "azure-platform-key")
    monkeypatch.setattr(
        settings,
        "provider_azure_openai_api_base",
        "https://lodge-api-test.openai.azure.com/openai/v1",
    )
    monkeypatch.setattr(settings, "provider_openai_api_key", "openai-platform-key")
    monkeypatch.setattr(settings, "openai_embedding_model", "openai:api-credits-embedding")
    db_session.add(
        LLMModel(
            provider="azure_openai",
            model_id="api-credits-chat",
            display_name="Credits chat",
            enabled=True,
            supports_tools=True,
            supports_vision=True,
            input_price_per_1m=1,
            output_price_per_1m=5,
        )
    )
    db_session.add(
        LLMModel(
            provider="openai",
            model_id="api-credits-embedding",
            display_name="Credits embedding",
            enabled=True,
            supports_embedding=True,
            embedding_dimensions=1536,
            input_price_per_1m=0.02,
            output_price_per_1m=0,
        )
    )


def test_credit_grant_and_revoke(admin_client, db_session, monkeypatch):
    from backend.models.audit.logs import AuditLog

    _credit_catalog(db_session, monkeypatch)
    tenant = Tenant(
        name="Consultant",
        slug="consultant-credits",
        settings_json={
            "max_projects": 3,
            "ai_funding": {"mode": "customer_only", "included_monthly_usd": 0},
        },
    )
    db_session.add(tenant)
    db_session.commit()
    url = f"/api/admin/tenants/{tenant.id}/ai-credits"

    setup = admin_client.get(f"/api/admin/tenants/{tenant.id}/ai-funding").json()
    assert {"provider": "azure_openai", "model": "api-credits-chat"}.items() <= next(
        m for m in setup["credit_models"] if m["model"] == "api-credits-chat"
    ).items()

    response = admin_client.put(
        url, json={"provider": "azure_openai", "model": "api-credits-chat", "monthly_usd": 40}
    )
    assert response.status_code == 200, response.text
    policy = response.json()["policy"]
    assert policy["mode"] == "funded"
    assert policy["included_monthly_usd"] == 40
    assert policy["agent_model"] == {"provider": "azure_openai", "model": "api-credits-chat"}
    assert response.json()["usage"]["remaining_usd"] == 40
    db_session.refresh(tenant)
    assert tenant.settings_json["max_projects"] == 3

    response = admin_client.delete(url)
    assert response.status_code == 200, response.text
    assert response.json()["policy"]["mode"] == "customer_only"
    assert response.json()["policy"]["agent_model"] is None

    events = db_session.exec(
        select(AuditLog.event_type).where(AuditLog.target_id == str(tenant.id))
    ).all()
    assert "tenant.ai_credits.granted" in events
    assert "tenant.ai_credits.revoked" in events


def test_credit_grant_explains_what_is_wrong(admin_client, db_session, monkeypatch):
    _credit_catalog(db_session, monkeypatch)
    tenant = Tenant(name="Consultant two", slug="consultant-credits-two")
    db_session.add(tenant)
    db_session.commit()
    url = f"/api/admin/tenants/{tenant.id}/ai-credits"
    unknown = admin_client.put(
        url, json={"provider": "azure_openai", "model": "missing", "monthly_usd": 40}
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"] == "This model is not available."
    zero = admin_client.put(
        url, json={"provider": "azure_openai", "model": "api-credits-chat", "monthly_usd": 0}
    )
    assert zero.status_code == 422
    assert "Monthly credits" in zero.json()["detail"]
    db_session.refresh(tenant)
    assert "ai_funding" not in (tenant.settings_json or {})


def test_credit_grant_denies_non_admin(user_client):
    url = "/api/admin/tenants/00000000-0000-4000-8000-000000000001/ai-credits"
    body = {"provider": "azure_openai", "model": "gpt-6.1-terra", "monthly_usd": 10}
    assert user_client.put(url, json=body).status_code == 403
    assert user_client.delete(url).status_code == 403
