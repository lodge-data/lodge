"""Tenant-plan constraints for research-agent model selection."""

from __future__ import annotations

from collections.abc import Iterable

from sqlmodel import Session

from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.pipelines.llm_models import LLMModel
from backend.modules.tenants.settings import get_tenant_included_agent


def models_allowed_by_tenant_plan(
    session: Session,
    rows: Iterable[LLMModel],
) -> list[LLMModel]:
    """Return only models the ambient tenant's plan permits."""
    included = get_tenant_included_agent(session, get_tenant_id())
    if included is None:
        return list(rows)
    return [row for row in rows if (row.provider, row.model_id) == included]


__all__ = ["models_allowed_by_tenant_plan"]
