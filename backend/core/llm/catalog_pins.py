"""Models the catalog sync must never disable, because something runs on them.

A model is pinned when a tenant's AI funding policy names it (an included
model, the pinned agent model, or the customer takeover model), when a tenant
or the platform chose it as the agent or embedding model, or when it is the
model the platform's agent resolves to with no model configured. Disabling
any of these would break that workload the moment the sync ran, so the sync
keeps them and reports that the provider no longer lists them.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.llm.registry_store import split_model_reference
from backend.core.settings.store import refresh_overrides_if_stale
from backend.models.pipelines.llm_models import LLMModel
from backend.models.tenants.tenant_config_overrides import TenantConfigOverride
from backend.models.tenants.tenants import Tenant

logger = logging.getLogger(__name__)

#: ``(provider, model_id)``; provider ``None`` pins the id on every provider,
#: for a legacy bare reference that does not name one.
ModelRef = tuple[Optional[str], str]

#: Settings that hold a model reference, globally and per tenant.
_MODEL_SETTING_KEYS = ("agent_model", "openai_embedding_model")


def _reference(value: Any) -> Optional[ModelRef]:
    """Parse a stored model setting exactly as model resolution does."""
    if not isinstance(value, str) or not value.strip():
        return None
    return split_model_reference(value.strip())


def _route(value: Any) -> Optional[ModelRef]:
    if not isinstance(value, dict):
        return None
    provider, model = value.get("provider"), value.get("model")
    if isinstance(provider, str) and isinstance(model, str) and provider and model:
        return provider.strip(), model.strip()
    return None


def _policy_refs(raw: Any) -> set[ModelRef]:
    """Every model a raw ``ai_funding`` policy names, read without validating it.

    A policy that fails validation still pins what it names: the sync must not
    be the thing that breaks a tenant whose stored policy has drifted.
    """
    if not isinstance(raw, dict):
        return set()
    refs: set[ModelRef] = set()
    included = raw.get("included_models")
    for item in included if isinstance(included, list) else []:
        route = _route(item)
        if route is not None:
            refs.add(route)
    agent = _route(raw.get("agent_model"))
    if agent is not None:
        refs.add(agent)
    provider, model = raw.get("customer_provider"), raw.get("customer_model")
    if isinstance(provider, str) and isinstance(model, str) and provider and model:
        refs.add((provider, model))
    return refs


def _platform_default_agent(session: Session) -> Optional[ModelRef]:
    """The model the platform agent resolves to when no agent model is set.

    Ranked over every enabled tool-capable Codex row rather than the ones
    available right now: the sync runs as the system principal, which never
    sees the Codex login as available, and the default must hold for the
    administrators who do.
    """
    from backend.core.llm.dispatch import preferred_codex_agent_row

    rows = session.exec(
        select(LLMModel).where(
            LLMModel.provider == "chatgpt_codex",
            LLMModel.enabled == True,  # noqa: E712
            LLMModel.supports_tools == True,  # noqa: E712
        )
    ).all()
    row = preferred_codex_agent_row(list(rows))
    return (row.provider, row.model_id) if row is not None else None


def pinned_model_refs(session: Session) -> set[ModelRef]:
    """Every model reference a tenant policy, a setting or the platform agent pins."""
    refresh_overrides_if_stale(session)
    refs = _policy_refs(settings.default_tenant_ai_funding)
    for key in _MODEL_SETTING_KEYS:
        ref = _reference(getattr(settings, key, None))
        if ref is not None:
            refs.add(ref)
    if not str(settings.agent_model or "").strip():
        default_agent = _platform_default_agent(session)
        if default_agent is not None:
            refs.add(default_agent)
    funding_key = col(Tenant.settings_json)["ai_funding"]
    for policy in session.exec(select(funding_key).where(funding_key.isnot(None))).all():
        refs |= _policy_refs(policy)
    overrides = session.exec(
        select(TenantConfigOverride.value).where(
            col(TenantConfigOverride.key).in_(_MODEL_SETTING_KEYS),
            TenantConfigOverride.is_secret == False,  # noqa: E712
        )
    ).all()
    for value in overrides:
        ref = _reference(value)
        if ref is not None:
            refs.add(ref)
    return refs


def is_pinned(refs: set[ModelRef], provider: str, model_id: str) -> bool:
    return (provider, model_id) in refs or (None, model_id) in refs


__all__ = ["ModelRef", "is_pinned", "pinned_model_refs"]
