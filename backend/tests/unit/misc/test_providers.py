"""Unit tests for provider helpers."""

from __future__ import annotations

import pytest

from backend.core.llm.providers import (
    PROVIDERS,
    configured_providers,
    normalize_openai_compat_api_base,
    provider_configured,
    provider_credentials,
)

pytestmark = pytest.mark.unit


class TestProviderConfigured:
    def test_known_provider_without_key_not_configured(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_openai_api_key", "")
        assert provider_configured("openai") is False

    def test_known_provider_with_key_configured(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_openai_api_key", "sk-test")
        assert provider_configured("openai") is True

    def test_custom_needs_base_url_even_with_key(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_custom_api_key", "sk-test")
        monkeypatch.setattr(settings, "provider_custom_api_base", "")
        assert provider_configured("custom") is False

    def test_custom_with_key_and_base_configured(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_custom_api_key", "sk-test")
        monkeypatch.setattr(
            settings, "provider_custom_api_base", "https://api.self-hosted.example/v1"
        )
        assert provider_configured("custom") is True

    def test_azure_portal_chat_completions_url_is_normalized(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_azure_openai_api_key", "az-test")
        monkeypatch.setattr(
            settings,
            "provider_azure_openai_api_base",
            "https://example-ai.services.ai.azure.com/openai/v1/chat/completions",
        )
        _key, api_base = provider_credentials("azure_openai")
        assert api_base == "https://example-ai.services.ai.azure.com/openai/v1"
        assert provider_configured("azure_openai") is True

    def test_openai_compat_root_is_unchanged(self):
        assert (
            normalize_openai_compat_api_base("https://lodge.openai.azure.com/openai/v1/")
            == "https://lodge.openai.azure.com/openai/v1"
        )

    def test_azure_openai_needs_its_resource_base(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_azure_openai_api_key", "az-test")
        monkeypatch.setattr(settings, "provider_azure_openai_api_base", "")
        assert provider_configured("azure_openai") is False
        monkeypatch.setattr(
            settings, "provider_azure_openai_api_base", "https://lodge.openai.azure.com/openai/v1"
        )
        assert provider_configured("azure_openai") is True

    def test_customer_funded_providers_are_the_keyed_ones(self):
        from typing import get_args

        from backend.core.llm.providers import KEYED_PROVIDER_NAMES
        from backend.core.settings.store import SECRET_KEYS
        from backend.modules.metering.policy import AIFundingPolicy

        literal = AIFundingPolicy.model_fields["customer_provider"].annotation
        allowed = {arg for arg in get_args(get_args(literal)[0])}
        assert allowed == set(KEYED_PROVIDER_NAMES)
        assert "chatgpt_codex" not in allowed
        # Every keyed provider's key is a secret at rest.
        for name in KEYED_PROVIDER_NAMES:
            assert f"provider_{name}_api_key" in SECRET_KEYS

    def test_unknown_provider_not_configured(self):
        assert provider_configured("nonexistent") is False

    def test_chatgpt_codex_uses_local_auth_availability(self, monkeypatch):
        import backend.core.llm.chatgpt_codex as chatgpt_codex

        monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)
        assert provider_configured("chatgpt_codex") is True

        monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: False)
        assert provider_configured("chatgpt_codex") is False


class TestProviderCredentials:
    def test_known_provider_returns_key_and_base(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_openai_api_key", "sk-prod")
        monkeypatch.setattr(settings, "provider_openai_api_base", "https://api.openai.com/v1")
        key, base = provider_credentials("openai")
        assert key == "sk-prod"
        assert base == "https://api.openai.com/v1"

    def test_unknown_provider_returns_nones(self):
        key, base = provider_credentials("nonexistent")
        assert key is None
        assert base is None

    def test_uses_default_api_base_when_setting_blank(self, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "provider_openai_api_key", "sk-prod")
        monkeypatch.setattr(settings, "provider_openai_api_base", "")
        _, base = provider_credentials("openai")
        # Falls back to the default from the PROVIDERS registry.
        assert base == PROVIDERS["openai"].default_api_base

    def test_chatgpt_codex_returns_non_secret_sentinel_and_base(self, monkeypatch):
        import backend.core.llm.chatgpt_codex as chatgpt_codex

        monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: True)

        key, base = provider_credentials("chatgpt_codex")

        assert key == "codex-login"
        assert base == "https://chatgpt.com/backend-api/codex"


class TestConfiguredProviders:
    def test_lists_only_configured(self, monkeypatch):
        from backend.config import settings

        # Clear all first, then set just openai.
        for p in PROVIDERS.values():
            if p.api_key_setting:
                monkeypatch.setattr(settings, p.api_key_setting, "")
        import backend.core.llm.chatgpt_codex as chatgpt_codex

        monkeypatch.setattr(chatgpt_codex, "chatgpt_codex_auth_available", lambda: False)
        monkeypatch.setattr(settings, "provider_openai_api_key", "sk-test")

        assert configured_providers() == ["openai"]


@pytest.fixture(autouse=True)
def _system_admin_context():
    """Provider/dispatch success cases run as a deployment operator."""
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with principal_scope(AccessPrincipal("user", "operator", True)), tenant_scope(None):
        yield
