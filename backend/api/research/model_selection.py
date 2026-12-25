"""Resolve an explicit chat model without switching providers on failure."""

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.research.model_policy import models_allowed_by_tenant_plan
from backend.core.llm.config import (
    AgentConfig,
    agent_client_type,
    resolve_agent_context_window,
    resolve_max_output_tokens,
)
from backend.core.llm.registry import resolve_credentials_for_model_id
from backend.modules.metering.customer_ai import AINotConfiguredError


def agent_config_for_model(session: Session, reference: str) -> AgentConfig:
    try:
        resolved = resolve_credentials_for_model_id(session, reference)
    except AINotConfiguredError:
        raise
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if resolved is None:
        raise HTTPException(
            status_code=400, detail="Selected model is unavailable. Choose an available model."
        )
    row, api_key, base_url = resolved
    if not row.supports_tools or not models_allowed_by_tenant_plan(session, [row]):
        raise HTTPException(
            status_code=400, detail="Selected model is not available for this workspace."
        )
    return AgentConfig(
        api_key=api_key,
        base_url=base_url,
        model=row.model_id,
        provider=row.provider,
        client_type=agent_client_type(row),
        supports_reasoning=row.supports_reasoning,
        supports_vision=row.supports_vision,
        max_output_tokens=resolve_max_output_tokens(session),
        context_window=resolve_agent_context_window(row.context_window),
    )
