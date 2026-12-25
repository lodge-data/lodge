"""The agent's per-turn output ceiling must never silently collapse.

At the old hard-coded 4096 a well-formatted React component did not fit in a
single tool call, so the model minified its own source to make writes land. A
bad override must fall back to the deployment default rather than reintroduce
that ceiling, and every AgentLoop call site must read the same value.
"""

from __future__ import annotations

import pytest

from backend.config import settings
from backend.core.llm.dispatch import AgentConfig, resolve_max_output_tokens


def _config(**overrides) -> AgentConfig:
    return AgentConfig(
        api_key="key",
        base_url=None,
        model="test-model",
        provider="openai",
        **overrides,
    )


def test_default_clears_a_realistic_source_file() -> None:
    # Roughly 4 characters per token; a 300-line component runs well past the
    # old 4096-token ceiling.
    assert settings.agent_max_output_tokens >= 16_000


def test_resolves_the_deployment_default_without_an_override() -> None:
    assert resolve_max_output_tokens(None) == settings.agent_max_output_tokens


@pytest.mark.parametrize("override", [0, -1, "", "not-a-number", None])
def test_unusable_override_falls_back_to_the_default(monkeypatch, override) -> None:
    monkeypatch.setattr(
        "backend.core.settings.tenant_store.resolve_setting",
        lambda session, key, tenant_id=None: override,
    )

    assert resolve_max_output_tokens(None) == settings.agent_max_output_tokens


def test_honours_a_lower_override_for_a_smaller_model(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.core.settings.tenant_store.resolve_setting",
        lambda session, key, tenant_id=None: 8192,
    )

    assert resolve_max_output_tokens(None) == 8192


def test_config_ceiling_falls_back_when_unset() -> None:
    """An AgentConfig built without the field (legacy or test construction)
    must still get a workable ceiling, not zero."""

    assert _config().output_token_ceiling == settings.agent_max_output_tokens


def test_config_ceiling_carries_the_resolved_override() -> None:
    assert _config(max_output_tokens=8192).output_token_ceiling == 8192
