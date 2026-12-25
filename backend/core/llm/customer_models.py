"""Model resolution for customer-only tenants (their own models and keys).

See ``backend.modules.metering.customer_ai`` for the policy. These resolvers
run first inside ``backend.core.llm.dispatch`` so every workload, including
ones that normally ask for a Lodge default model, uses the tenant's choice.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.llm.config import AgentConfig, EmbeddingConfig
from backend.core.llm.registry_store import resolve_credentials_for_model_id


def customer_only_agent(session: Session, *, require_vision: bool) -> AgentConfig | None:
    """The model a customer-only tenant chose, on its own key.

    Every workload, including ones that normally ask for the preferred Codex
    model (the resolution judge, vision extraction), runs on this model.
    Raises :class:`AINotConfiguredError` when the tenant has not connected it.
    """
    from backend.modules.metering.customer_ai import (
        AINotConfiguredError,
        ambient_customer_only_tenant,
        not_configured_message,
        tenant_model_reference,
    )

    tenant_id = ambient_customer_only_tenant(session)
    if tenant_id is None:
        return None
    reference = tenant_model_reference(session, tenant_id, "agent_model")
    resolved = resolve_credentials_for_model_id(session, reference) if reference else None
    if resolved is None:
        raise AINotConfiguredError("AI model", not_configured_message("AI model"))
    row, api_key, base_url = resolved
    if not row.supports_tools:
        raise AINotConfiguredError(
            "AI model", "Choose an AI model that supports tool use in AI settings."
        )
    if require_vision and not row.supports_vision:
        raise AINotConfiguredError(
            "vision",
            "This feature reads images. Choose an AI model that accepts images in AI settings.",
        )
    from backend.core.llm.dispatch import _row_agent_config

    return _row_agent_config(session, row, api_key, base_url)


def customer_embedding_config(session: Session) -> EmbeddingConfig | None:
    """The embedding model a customer-only tenant chose, on its own key.

    None for every other tenant. Raises :class:`AINotConfiguredError` when a
    customer-only tenant has not chosen and connected a supported model.
    """
    from backend.modules.metering.customer_ai import (
        CUSTOMER_EMBEDDING_DIMENSIONS,
        AINotConfiguredError,
        ambient_customer_only_tenant,
        customer_embedding_model,
        not_configured_message,
        tenant_model_reference,
    )

    tenant_id = ambient_customer_only_tenant(session)
    if tenant_id is None:
        return None
    choice = customer_embedding_model(
        tenant_model_reference(session, tenant_id, "openai_embedding_model")
    )
    resolved = (
        resolve_credentials_for_model_id(session, f"{choice.provider}:{choice.model}")
        if choice is not None
        else None
    )
    if resolved is None or not resolved[0].supports_embedding:
        raise AINotConfiguredError("embedding", not_configured_message("embedding"))
    row, api_key, base_url = resolved
    return EmbeddingConfig(
        api_key=api_key,
        base_url=base_url or None,
        model=row.model_id,
        dimensions=CUSTOMER_EMBEDDING_DIMENSIONS,
        provider=row.provider,
    )
