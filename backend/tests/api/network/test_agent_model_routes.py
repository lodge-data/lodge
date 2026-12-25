"""Model selection boundaries for Lodge chat."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.core.llm.dispatch import AgentConfig


def test_agent_model_picker_lists_tool_capable_models_from_any_provider(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    non_codex = SimpleNamespace(
        provider="openrouter",
        model_id="anthropic/claude-3-5-sonnet",
        display_name="Claude 3.5 Sonnet",
        context_window=200_000,
        supports_tools=True,
        supports_vision=True,
    )
    no_tools = SimpleNamespace(
        provider="openrouter",
        model_id="example/no-tools",
        display_name="No Tools",
        context_window=32_000,
        supports_tools=False,
        supports_vision=False,
    )
    monkeypatch.setattr(
        "backend.core.llm.registry.list_models",
        lambda _session, *, only_available: [non_codex, no_tools],
    )
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        # Accepts enforce_spend_limits: the picker resolves the default with
        # the spend gate off, because marking a default is not a spend.
        lambda _session, **_kwargs: SimpleNamespace(
            provider=non_codex.provider,
            model=non_codex.model_id,
        ),
    )

    response = admin_client.get("/api/research/models")

    assert response.status_code == 200
    assert response.json() == [
        {
            "provider": "openrouter",
            "model_id": "anthropic/claude-3-5-sonnet",
            "display_name": "Claude 3.5 Sonnet",
            "context_window": 200_000,
            "supports_vision": True,
            "is_default": True,
            "funding": "included",
        }
    ]


def test_included_plan_hides_and_rejects_other_agent_models(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    luna = SimpleNamespace(
        provider="openai",
        model_id="gpt-5.6-luna",
        display_name="GPT-5.6 Luna",
        context_window=1_050_000,
        supports_tools=True,
        supports_vision=True,
    )
    other = SimpleNamespace(
        provider="chatgpt_codex",
        model_id="gpt-5.6-sol",
        display_name="GPT-5.6 Sol",
        context_window=1_050_000,
        supports_tools=True,
        supports_vision=True,
    )
    fallback = AgentConfig(
        api_key="sk-test",
        base_url=None,
        model=luna.model_id,
        provider=luna.provider,
    )
    monkeypatch.setattr(
        "backend.core.llm.registry.list_models",
        lambda _session, *, only_available: [other, luna],
    )
    monkeypatch.setattr(
        "backend.modules.tenants.settings.get_tenant_included_agent",
        lambda _session, _tenant_id: (luna.provider, luna.model_id),
    )
    monkeypatch.setattr(
        "backend.api.research.model_policy.get_tenant_included_agent",
        lambda _session, _tenant_id: (luna.provider, luna.model_id),
    )
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda _session, **_kwargs: fallback,
    )

    response = admin_client.get("/api/research/models")

    assert response.status_code == 200
    assert [row["model_id"] for row in response.json()] == ["gpt-5.6-luna"]


def test_picker_defaults_to_a_covered_model_and_reports_who_pays(
    admin_client: TestClient,
    monkeypatch,
) -> None:
    """Each row says how it would be paid for, and the default is the resolved agent.

    ``get_active_agent`` already moves an organization off a model its credits
    do not cover (see test_chat_model_funding), so the picker marks that one.
    """
    covered = SimpleNamespace(
        provider="openai",
        model_id="gpt-6-luna",
        display_name="GPT-6 Luna",
        context_window=400_000,
        supports_tools=True,
        supports_vision=True,
    )
    other = SimpleNamespace(
        provider="azure_openai",
        model_id="gpt-6.1-terra",
        display_name="GPT-6.1 Terra (Azure)",
        context_window=400_000,
        supports_tools=True,
        supports_vision=True,
    )
    funding = {"gpt-6-luna": "included", "gpt-6.1-terra": "unavailable"}
    monkeypatch.setattr(
        "backend.core.llm.registry.list_models",
        lambda _session, *, only_available: [covered, other],
    )
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda _session, **_kwargs: SimpleNamespace(
            provider=covered.provider, model=covered.model_id
        ),
    )
    monkeypatch.setattr(
        "backend.modules.metering.ai_funding.ChatFunding.__init__",
        lambda self, _session, _tenant: None,
    )
    monkeypatch.setattr(
        "backend.modules.metering.ai_funding.ChatFunding.of",
        lambda self, _provider, model: funding[model],
    )

    response = admin_client.get("/api/research/models")

    assert response.status_code == 200
    assert [(row["model_id"], row["is_default"], row["funding"]) for row in response.json()] == [
        ("gpt-6-luna", True, "included"),
        ("gpt-6.1-terra", False, "unavailable"),
    ]
