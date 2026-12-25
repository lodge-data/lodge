"""The real authenticated model picker excludes the operator's Codex login."""

import pytest

from backend.config import settings
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenants import Tenant


@pytest.fixture
def models(db_session, monkeypatch):
    import backend.core.llm.chatgpt_codex as codex

    monkeypatch.setattr(codex, "chatgpt_codex_auth_available", lambda: True)
    monkeypatch.setattr(settings, "provider_openai_api_key", "test-api-key")
    for provider in ("openai", "chatgpt_codex"):
        db_session.add(
            LLMModel(
                provider=provider,
                model_id="access-test",
                display_name=provider,
                enabled=True,
                supports_tools=True,
                client_type="chatgpt_codex" if provider == "chatgpt_codex" else "openai_compat",
            )
        )
    db_session.commit()


def _providers(client):
    response = client.get("/api/research/models")
    assert response.status_code == 200, response.text
    return {model["provider"] for model in response.json()}


def test_customer_picker_excludes_codex(user_client, models):
    assert "chatgpt_codex" not in _providers(user_client)
    assert "openai" in _providers(user_client)


def test_system_admin_picker_includes_codex(admin_client, models):
    assert "chatgpt_codex" in _providers(admin_client)


def test_tenant_admin_picker_excludes_codex(admin_client, admin_user, db_session, models):
    tenant = Tenant(name="Customer", slug="codex-customer")
    db_session.add(tenant)
    db_session.flush()
    admin_user.tenant_id = tenant.id
    db_session.add(admin_user)
    db_session.commit()
    assert "chatgpt_codex" not in _providers(admin_client)


def test_system_admin_impersonating_tenant_can_use_codex(admin_client, db_session, models):
    tenant = Tenant(name="Customer", slug="codex-impersonated")
    db_session.add(tenant)
    db_session.commit()
    admin_client.headers["X-Tenant-Id"] = str(tenant.id)
    assert "chatgpt_codex" in _providers(admin_client)
    assert admin_client.get("/api/admin/config").status_code == 403


@pytest.mark.parametrize("as_admin", [False, True])
def test_personal_api_key_cannot_bypass_picker_boundary(
    admin_client, normal_user, models, as_admin
):
    body = {"name": "codex-access-test"}
    if not as_admin:
        body["user_id"] = str(normal_user.id)
    response = admin_client.post("/api/api-keys", json=body)
    assert response.status_code == 201, response.text
    admin_client.headers["Authorization"] = "Bearer " + response.json()["plaintext"]
    response = admin_client.get("/api/research/models")
    assert response.status_code == 403
    assert "not available to API keys" in response.json()["detail"]
