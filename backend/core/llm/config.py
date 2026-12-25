"""Resolved model configuration shared by LLM dispatch paths."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Optional

from sqlmodel import Session

from backend.config import settings
from backend.core.llm.providers import PROVIDERS
from backend.models.pipelines.llm_models import LLMModel

logger = logging.getLogger(__name__)

DEFAULT_AGENT_CONTEXT_WINDOW = 128_000


def resolve_agent_context_window(context_window: int | None) -> int:
    """Return a usable model context window for agent-loop budgeting."""
    if context_window is not None and context_window > 0:
        return context_window
    return DEFAULT_AGENT_CONTEXT_WINDOW


@dataclass(frozen=True)
class AgentConfig:
    api_key: str = field(repr=False)
    base_url: Optional[str]
    model: str
    provider: str
    client_type: str = "openai_compat"
    supports_reasoning: bool = False
    supports_vision: bool = False
    max_output_tokens: int = 0
    context_window: int = DEFAULT_AGENT_CONTEXT_WINDOW
    user_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None

    @property
    def output_token_ceiling(self) -> int:
        """Return the configured ceiling or the deployment default."""
        return self.max_output_tokens or settings.agent_max_output_tokens

    @property
    def images_to_model(self) -> bool:
        """Whether the resolved transport sends rendered images to the model."""
        return self.supports_vision


@dataclass(frozen=True)
class EmbeddingConfig:
    api_key: str
    base_url: Optional[str]
    model: str
    dimensions: int
    provider: str
    expected_artifact_sha256: str | None = None


def agent_client_type(model: LLMModel) -> str:
    """Resolve an explicit model override or the provider's proven transport."""
    if model.client_type in {"responses_websocket", "native"}:
        return "responses_websocket"
    provider = PROVIDERS.get(model.provider)
    return provider.client_type if provider is not None else "openai_compat"


def resolve_max_output_tokens(session: Session) -> int:
    """Resolve a positive per-turn output ceiling for the ambient tenant."""
    from backend.core.settings.tenant_store import resolve_setting

    default = settings.agent_max_output_tokens
    try:
        resolved = int(resolve_setting(session, "agent_max_output_tokens") or default)
    except (TypeError, ValueError):
        logger.warning("Ignoring unusable agent_max_output_tokens override; using %d", default)
        return default
    if resolved <= 0:
        logger.warning("Ignoring non-positive agent_max_output_tokens; using %d", default)
        return default
    return resolved
