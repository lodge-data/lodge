"""Provider identity must survive model selection and availability checks."""

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import select

from backend.api.research.model_selection import agent_config_for_model
from backend.config import settings
from backend.core.agent.loop.responses_compaction import response_headers
from backend.core.llm.client import make_async_chat_client, make_sync_chat_client
from backend.core.llm.dispatch import get_active_agent
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines.llm_models import LLMModel


@pytest.fixture
def shared_models(db_session, monkeypatch):
    monkeypatch.setattr(settings, "provider_openai_api_key", "test-api-key")
    monkeypatch.setattr("backend.core.llm.chatgpt_codex.chatgpt_codex_auth_available", lambda: True)
    for provider in ("chatgpt_codex", "openai"):
        db_session.add(
            LLMModel(
                provider=provider,
                model_id="shared-model",
                display_name=provider,
                enabled=True,
                supports_tools=True,
                client_type="chatgpt_codex",
            )
        )
    db_session.commit()


@pytest.mark.parametrize("provider", ["openai", "chatgpt_codex"])
def test_explicit_selection_preserves_provider(db_session, shared_models, provider):
    with principal_scope(AccessPrincipal("user", "admin", True)):
        agent = agent_config_for_model(db_session, f"{provider}:shared-model")
    assert agent.provider == provider
    assert agent.model == "shared-model"
    assert agent.api_key == ("test-api-key" if provider == "openai" else "codex-login")
    assert agent.client_type == ("responses_websocket" if provider == "openai" else "chatgpt_codex")


def test_customer_picker_and_execution_agree_for_stale_transport_label(
    user_client, db_session, shared_models
):
    response = user_client.get("/api/research/models")
    assert response.status_code == 200
    assert [(row["provider"], row["model_id"]) for row in response.json()] == [
        ("openai", "shared-model")
    ]
    with principal_scope(AccessPrincipal("user", "customer")):
        assert agent_config_for_model(db_session, "openai:shared-model").provider == "openai"
        with pytest.raises(HTTPException) as error:
            agent_config_for_model(db_session, "chatgpt_codex:shared-model")
        assert error.value.status_code == 400


@pytest.mark.parametrize("reference", ["shared-model", "openai:missing", "missing"])
def test_ambiguous_or_missing_selection_cannot_fall_back(db_session, shared_models, reference):
    with principal_scope(AccessPrincipal("user", "admin", True)):
        with pytest.raises(HTTPException) as error:
            agent_config_for_model(db_session, reference)
    assert error.value.status_code == 400


@pytest.mark.parametrize("attribute", ["enabled", "supports_tools"])
def test_unusable_selection_is_rejected(db_session, shared_models, attribute):
    row = db_session.exec(select(LLMModel).where(LLMModel.provider == "openai")).one()
    setattr(row, attribute, False)
    db_session.add(row)
    db_session.commit()
    with principal_scope(AccessPrincipal("user", "admin", True)):
        with pytest.raises(HTTPException) as error:
            agent_config_for_model(db_session, "openai:shared-model")
    assert error.value.status_code == 400


def test_plan_bound_selection_cannot_escape_provider(db_session, shared_models, monkeypatch):
    monkeypatch.setattr(
        "backend.api.research.model_policy.get_tenant_included_agent",
        lambda *_: ("openai", "shared-model"),
    )
    with principal_scope(AccessPrincipal("user", "admin", True)):
        assert agent_config_for_model(db_session, "openai:shared-model").provider == "openai"
        with pytest.raises(HTTPException) as error:
            agent_config_for_model(db_session, "chatgpt_codex:shared-model")
    assert error.value.status_code == 400


def test_configured_api_model_never_falls_back_to_codex(db_session, shared_models, monkeypatch):
    monkeypatch.setattr(settings, "agent_model", "openai:shared-model")
    with principal_scope(AccessPrincipal("user", "admin", True)):
        assert get_active_agent(db_session, enforce_spend_limits=False).provider == "openai"
        monkeypatch.setattr(settings, "provider_openai_api_key", "")
        with pytest.raises(RuntimeError, match="unavailable"):
            get_active_agent(db_session, enforce_spend_limits=False)


def test_ambiguous_configured_model_requires_provider(db_session, shared_models, monkeypatch):
    monkeypatch.setattr(settings, "agent_model", "shared-model")
    with principal_scope(AccessPrincipal("user", "admin", True)):
        with pytest.raises(RuntimeError, match="multiple providers"):
            get_active_agent(db_session, enforce_spend_limits=False)


def test_missing_codex_login_is_not_offered(admin_client, shared_models, monkeypatch):
    monkeypatch.setattr(
        "backend.core.llm.chatgpt_codex.chatgpt_codex_auth_available", lambda: False
    )
    response = admin_client.get("/api/research/models")
    assert response.status_code == 200
    assert {row["provider"] for row in response.json()} == {"openai"}


@pytest.mark.asyncio
async def test_api_transports_never_read_codex_credentials(db_session, shared_models, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("OpenAI API attempted to load ChatGPT login credentials")

    monkeypatch.setattr("backend.core.llm.chatgpt_codex.load_chatgpt_codex_auth", forbidden)
    monkeypatch.setattr(
        "backend.core.agent.loop.responses_compaction.chatgpt_codex_headers", forbidden
    )
    with principal_scope(AccessPrincipal("user", "customer")), tenant_scope(None):
        agent = agent_config_for_model(db_session, "openai:shared-model")
        sync_client = make_sync_chat_client(agent, funded=False)
        async_client = make_async_chat_client(agent, funded=False)
        assert sync_client.api_key == async_client.api_key == "test-api-key"
        assert str(sync_client.base_url) == "https://api.openai.com/v1/"
        assert response_headers(
            api_key=agent.api_key, provider=agent.provider, prompt_cache_key="test"
        ) == {"Authorization": "Bearer test-api-key"}
        sync_client.close()
        await async_client.close()


def test_qualified_model_reference_preserves_maximum_model_id():
    from backend.api.research.contracts import StreamRequest

    reference = "p" * 64 + ":" + "m" * 256
    body = StreamRequest(question="test", project_id=uuid.uuid4(), model_id=reference)
    assert body.model_id == reference


def test_unique_legacy_model_id_is_still_supported(db_session, shared_models):
    row = db_session.exec(select(LLMModel).where(LLMModel.provider == "openai")).one()
    row.model_id = "unique-api-model"
    db_session.add(row)
    db_session.commit()
    with principal_scope(AccessPrincipal("user", "customer")):
        assert agent_config_for_model(db_session, "unique-api-model").provider == "openai"


def test_admin_config_saves_provider_qualified_default(admin_client, shared_models):
    response = admin_client.patch(
        "/api/admin/config", json={"key": "agent_model", "value": "openai:shared-model"}
    )
    assert response.status_code == 200, response.text
    response = admin_client.get("/api/research/models")
    assert response.status_code == 200
    assert [(row["provider"], row["model_id"]) for row in response.json() if row["is_default"]] == [
        ("openai", "shared-model")
    ]
    response = admin_client.patch(
        "/api/admin/config", json={"key": "agent_model", "value": "shared-model"}
    )
    assert response.status_code == 400
    response = admin_client.get("/api/research/models")
    assert [row["provider"] for row in response.json() if row["is_default"]] == ["openai"]


@pytest.mark.parametrize(
    ("reference", "status"),
    [("openai:shared-model", 404), ("openai:missing", 400), ("shared-model", 400)],
)
def test_stream_resolves_selection_before_default(
    admin_client, shared_models, project, monkeypatch, reference, status
):
    monkeypatch.setattr("backend.api.research.router._session_factory", object())

    def forbidden_default(*args, **kwargs):
        pytest.fail("An explicit model selection consulted the default provider")

    monkeypatch.setattr("backend.core.llm.dispatch.get_active_agent", forbidden_default)
    response = admin_client.post(
        "/api/research/stream",
        json={
            "project_id": str(project.id),
            "conversation_id": str(uuid.uuid4()),
            "question": "test",
            "model_id": reference,
        },
    )
    # A valid selection reaches the missing conversation; invalid selections stop first.
    assert response.status_code == status, response.text
    if status == 404:
        assert "Conversation not found" in response.text


def test_unavailable_tenant_model_cannot_use_unrelated_legacy_default(db_session, monkeypatch):
    monkeypatch.setattr(settings, "agent_model", "unregistered-global-model")
    monkeypatch.setitem(settings.__dict__, "agent_api_key", "test-api-key")
    from backend.core.settings.tenant_store import resolve_setting

    monkeypatch.setattr(
        "backend.core.settings.tenant_store.resolve_setting",
        lambda session, key: (
            "missing-tenant-model" if key == "agent_model" else resolve_setting(session, key)
        ),
    )
    with principal_scope(AccessPrincipal("user", "customer")):
        with pytest.raises(RuntimeError, match="unavailable"):
            get_active_agent(db_session, enforce_spend_limits=False)
