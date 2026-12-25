"""Model lookup helpers for connector preview cost estimates."""

from __future__ import annotations

from typing import Any, Optional

from sqlmodel import Session, select

from backend.core.llm.dispatch import get_active_agent, get_active_embedder
from backend.core.llm.registry import find_by_provider_and_id
from backend.models.pipelines.llm_models import LLMModel


def _resolve_pricing_models(
    session: Session,
) -> tuple[Optional[LLMModel], Optional[LLMModel], list[str]]:
    """Look up the active agent + embedding models for cost calculations.

    Resolution only: this reads pricing off the registry to *estimate* what
    a preview would cost and never calls a model, so it skips the spend
    gate. Refusing here would hide the cost estimate from precisely the
    tenant who has run out of budget and needs to see it.
    """
    warnings: list[str] = []
    agent_model: Optional[LLMModel] = None
    embed_model: Optional[LLMModel] = None

    try:
        agent_cfg = get_active_agent(session, enforce_spend_limits=False)
        candidates = session.exec(
            select(LLMModel).where(LLMModel.model_id == agent_cfg.model)
        ).all()
        for c in candidates:
            if c.provider == agent_cfg.provider:
                agent_model = c
                break
        if agent_model is None and candidates:
            agent_model = candidates[0]
        if agent_model is None:
            warnings.append(
                f"Active agent model {agent_cfg.model!r} not in registry; "
                "extraction cost will be reported as zero."
            )
    except RuntimeError as exc:
        warnings.append(f"Agent model not configured: {exc}")

    try:
        embed_cfg = get_active_embedder(session, enforce_spend_limits=False)
        embed_model = find_by_provider_and_id(session, embed_cfg.provider, embed_cfg.model)
        if embed_model is None:
            warnings.append(
                f"Active embedding model {embed_cfg.model!r} not in registry; "
                "embedding cost will be reported as zero."
            )
    except RuntimeError as exc:
        warnings.append(f"Embedding model not configured: {exc}")

    return agent_model, embed_model, warnings


def _model_summary(model: Optional[LLMModel]) -> Optional[dict[str, Any]]:
    if model is None:
        return None
    return {
        "provider": model.provider,
        "model_id": model.model_id,
        "display_name": model.display_name,
        "input_price_per_1m": model.input_price_per_1m,
        "output_price_per_1m": model.output_price_per_1m,
    }

