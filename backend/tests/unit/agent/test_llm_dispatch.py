"""Unit tests for active LLM dispatch selection."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.llm import dispatch
from backend.core.llm.dispatch import (
    EmbeddingModelMissingError,
    agent_client_type,
    available_codex_vision_model_ids,
    get_active_agent,
    get_active_embedder,
    get_codex_vision_agent,
    get_preferred_codex_agent,
    get_preferred_codex_vision_agent,
    has_preferred_codex_agent,
    resolve_agent_context_window,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines.llm_models import LLMModel
from backend.modules.metering.customer_ai import AINotConfiguredError
from backend.modules.tenants.service import create_tenant
from backend.modules.tenants.settings import TenantSettings, update_settings

pytestmark = pytest.mark.unit


def test_agent_context_window_falls_back_for_missing_or_invalid_metadata() -> None:
    assert resolve_agent_context_window(None) == 128_000
    assert resolve_agent_context_window(0) == 128_000
    assert resolve_agent_context_window(-1) == 128_000
    assert resolve_agent_context_window(272_000) == 272_000


def test_agent_transport_follows_provider_capability_and_model_override() -> None:
    openai_model = LLMModel(
        provider="openai",
        model_id="gpt-test",
        display_name="GPT Test",
        client_type="openai_compat",
    )
    custom_native = LLMModel(
        provider="custom",
        model_id="native-test",
        display_name="Native Test",
        client_type="native",
    )
    custom_compat = LLMModel(
        provider="custom",
        model_id="compat-test",
        display_name="Compat Test",
        client_type="openai_compat",
    )

    assert agent_client_type(openai_model) == "responses_websocket"
    assert agent_client_type(custom_native) == "responses_websocket"
    assert agent_client_type(custom_compat) == "openai_compat"


def _add_model(
    session: Session,
    *,
    provider: str,
    model_id: str,
    supports_tools: bool = True,
    supports_vision: bool = False,
    enabled: bool = True,
    context_window: int | None = None,
) -> LLMModel:
    row = LLMModel(
        provider=provider,
        model_id=model_id,
        display_name=model_id,
        supports_tools=supports_tools,
        supports_vision=supports_vision,
        client_type="chatgpt_codex" if provider == "chatgpt_codex" else "openai_compat",
        enabled=enabled,
        context_window=context_window,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def test_explicit_active_agent_model_still_wins(db_session: Session, monkeypatch):
    import backend.core.llm.chatgpt_codex as chatgpt_codex
    from backend.config import settings

    _add_model(
        db_session,
        provider="chatgpt_codex",
        model_id="gpt-5.3-codex",
        context_window=272_000,
    )
    _add_model(db_session, provider="chatgpt_codex", model_id="gpt-5.5")
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)
    monkeypatch.setattr(settings, "agent_model", "gpt-5.3-codex")

    agent = get_active_agent(db_session)

    assert agent.provider == "chatgpt_codex"
    assert agent.model == "gpt-5.3-codex"
    assert agent.api_key == "codex-login"
    assert agent.context_window == 272_000


def test_blank_active_agent_model_uses_preferred_available_codex_model(
    db_session: Session, monkeypatch
):
    import backend.core.llm.chatgpt_codex as chatgpt_codex
    from backend.config import settings

    _add_model(db_session, provider="chatgpt_codex", model_id="gpt-5.3-codex")
    _add_model(db_session, provider="chatgpt_codex", model_id="gpt-5.5")
    _add_model(db_session, provider="chatgpt_codex", model_id="gpt-5.4-pro")
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)
    monkeypatch.setattr(settings, "agent_model", "")

    agent = get_active_agent(db_session)

    assert agent.provider == "chatgpt_codex"
    assert agent.model == "gpt-5.5"
    assert agent.api_key == "codex-login"
    assert has_preferred_codex_agent(db_session) is True


def test_blank_active_agent_model_does_not_default_to_non_codex_model(
    db_session: Session, monkeypatch
):
    import backend.core.llm.chatgpt_codex as chatgpt_codex
    from backend.config import settings

    _add_model(db_session, provider="openai", model_id="gpt-non-codex")
    monkeypatch.setattr(settings, "provider_openai_api_key", "sk-test")
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: False)
    monkeypatch.setattr(settings, "agent_model", "")

    with pytest.raises(AINotConfiguredError, match="No chat model is connected") as refused:
        get_active_agent(db_session)
    assert refused.value.capability == "AI model"


def test_included_plan_pins_exact_openai_model_across_dispatch_paths(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.config import settings

    included = _add_model(
        db_session,
        provider="openai",
        model_id="gpt-5.6-luna",
        supports_vision=True,
        context_window=1_050_000,
    )
    included.client_type = "responses_websocket"
    db_session.add(included)
    _add_model(
        db_session,
        provider="chatgpt_codex",
        model_id="gpt-5.5",
        supports_vision=True,
    )
    tenant = create_tenant(db_session, name="Free tenant", slug="free-dispatch")
    update_settings(
        db_session,
        tenant.id,
        settings=TenantSettings(
            plan_tier="free",
            included_llm_tokens=5_000_000,
            included_agent_provider="openai",
            included_agent_model="gpt-5.6-luna",
        ),
    )
    db_session.commit()
    monkeypatch.setattr(settings, "provider_openai_api_key", "sk-test")
    monkeypatch.setattr(settings, "metering_enabled", True)

    with tenant_scope(tenant.id):
        active = get_active_agent(db_session)
        preferred = get_preferred_codex_agent(db_session)
        vision = get_preferred_codex_vision_agent(db_session)
        assert available_codex_vision_model_ids(db_session) == ["gpt-5.6-luna"]
        with pytest.raises(RuntimeError, match="limited"):
            get_codex_vision_agent(db_session, "gpt-5.5")

    assert {active.model, preferred.model, vision.model} == {"gpt-5.6-luna"}
    assert {active.provider, preferred.provider, vision.provider} == {"openai"}


def test_preferred_codex_agent_ignores_non_codex_chat_default(db_session: Session, monkeypatch):
    import backend.core.llm.chatgpt_codex as chatgpt_codex
    from backend.config import settings

    _add_model(db_session, provider="minimax", model_id="MiniMax-M1")
    _add_model(db_session, provider="chatgpt_codex", model_id="gpt-5.4")
    _add_model(db_session, provider="chatgpt_codex", model_id="gpt-5.5")
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)
    monkeypatch.setattr(settings, "agent_model", "MiniMax-M1")

    agent = get_preferred_codex_agent(db_session)

    assert agent.provider == "chatgpt_codex"
    assert agent.model == "gpt-5.5"
    assert agent.api_key == "codex-login"


def test_preferred_codex_vision_agent_skips_non_vision_models(db_session: Session, monkeypatch):
    import backend.core.llm.chatgpt_codex as chatgpt_codex

    _add_model(
        db_session,
        provider="chatgpt_codex",
        model_id="gpt-5.5",
        supports_vision=False,
    )
    _add_model(
        db_session,
        provider="chatgpt_codex",
        model_id="gpt-5.4",
        supports_vision=True,
    )
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)

    agent = get_preferred_codex_vision_agent(db_session)

    assert agent.model == "gpt-5.4"
    assert agent.supports_vision is True


def test_explicit_codex_vision_agent_uses_selected_model(db_session: Session, monkeypatch):
    import backend.core.llm.chatgpt_codex as chatgpt_codex

    _add_model(
        db_session,
        provider="chatgpt_codex",
        model_id="gpt-5.4-mini",
        supports_vision=True,
    )
    _add_model(
        db_session,
        provider="chatgpt_codex",
        model_id="gpt-5.5",
        supports_vision=True,
    )
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)

    agent = get_codex_vision_agent(db_session, "gpt-5.4-mini")

    assert agent.model == "gpt-5.4-mini"
    assert available_codex_vision_model_ids(db_session) == ["gpt-5.4-mini", "gpt-5.5"]


def test_explicit_codex_vision_agent_rejects_non_vision_model(db_session: Session, monkeypatch):
    import backend.core.llm.chatgpt_codex as chatgpt_codex

    _add_model(
        db_session,
        provider="chatgpt_codex",
        model_id="gpt-5.3-codex",
        supports_vision=False,
    )
    monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)

    with pytest.raises(RuntimeError, match="does not accept images"):
        get_codex_vision_agent(db_session, "gpt-5.3-codex")


@pytest.fixture(autouse=True)
def _system_admin_context(db_session: Session):
    """Provider/dispatch success cases run as a deployment operator.

    Depends on ``db_session``, whose own fixture reader would otherwise replace it.
    """
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with principal_scope(AccessPrincipal("user", "operator", True)), tenant_scope(None):
        yield


def test_an_unavailable_chosen_agent_model_is_an_ai_settings_refusal(
    db_session: Session, monkeypatch
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "agent_model", "openai:no-such-chat-model")

    with pytest.raises(AINotConfiguredError, match="chosen for this organization is unavailable"):
        get_active_agent(db_session)


def test_no_embedding_model_is_a_typed_ai_settings_refusal(
    db_session: Session, monkeypatch
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "openai_embedding_model", "")
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(dispatch, "_preferred_available_embedding_model", lambda _session: None)

    with pytest.raises(EmbeddingModelMissingError) as refused:
        get_active_embedder(db_session)
    # Answered by the app-wide 409 handler with the AI settings link, while
    # ingestion still recognises it and marks documents pending_embedding.
    assert isinstance(refused.value, AINotConfiguredError)
    assert refused.value.capability == "embedding"
    assert "No search model is connected" in refused.value.detail


def test_embedder_for_model_builds_the_named_embedder_or_returns_none(monkeypatch) -> None:
    embedding = LLMModel(
        provider="openai", model_id="text-embedding-3-small", supports_embedding=True
    )
    chat = LLMModel(provider="openai", model_id="gpt-5", supports_embedding=False)
    resolved = {
        "openai:text-embedding-3-small": (embedding, "key", ""),
        "openai:gpt-5": (chat, "key", ""),
    }
    monkeypatch.setattr(
        dispatch, "resolve_credentials_for_model_id", lambda session, ref: resolved.get(ref)
    )

    config = dispatch.embedder_for_model(None, "openai:text-embedding-3-small")
    assert config is not None
    assert (config.provider, config.model, config.dimensions, config.base_url) == (
        "openai",
        "text-embedding-3-small",
        1536,
        None,
    )
    assert dispatch.embedder_for_model(None, "openai:gpt-5") is None
    assert dispatch.embedder_for_model(None, "openai:missing") is None
