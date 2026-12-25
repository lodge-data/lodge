"""Customer-only AI: the tenant's own provider keys, or a clear refusal.

A tenant whose AI funding policy has ``mode="customer_only"`` never uses a
Lodge credential: not a platform key, not a dedicated funding key, not an
environment key, not the Codex login. Every path that would otherwise reach
for one calls :func:`refuse_platform_ai` first.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.core.middleware.tenant_context import get_tenant_id

AI_NOT_CONFIGURED = "ai_not_configured"
AI_SETTINGS_PATH = "/admin/ai"

# Document search vectors are stored at a fixed 1536 dimensions (the pgvector
# document collections), so a customer embedding model must be able to emit
# exactly this many. Entity-matching vectors (``entity_embeddings``) come from
# the M2 encoder, which is billed as compute, not from this model.
CUSTOMER_EMBEDDING_DIMENSIONS = 1536


class AINotConfiguredError(RuntimeError):
    """The tenant must connect its own provider before this AI work can run."""

    code = AI_NOT_CONFIGURED

    def __init__(self, capability: str, detail: str) -> None:
        self.capability = capability
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True)
class CustomerEmbeddingModel:
    """An embedding model a customer-only tenant may choose."""

    provider: str
    model: str
    label: str


# Every entry can emit CUSTOMER_EMBEDDING_DIMENSIONS through the provider's
# dimensions / outputDimensionality parameter.
CUSTOMER_EMBEDDING_MODELS: tuple[CustomerEmbeddingModel, ...] = (
    CustomerEmbeddingModel("openai", "text-embedding-3-small", "OpenAI text-embedding-3-small"),
    CustomerEmbeddingModel("openai", "text-embedding-3-large", "OpenAI text-embedding-3-large"),
    CustomerEmbeddingModel(
        "azure_openai", "text-embedding-3-small", "Azure OpenAI text-embedding-3-small"
    ),
    CustomerEmbeddingModel(
        "azure_openai", "text-embedding-3-large", "Azure OpenAI text-embedding-3-large"
    ),
    CustomerEmbeddingModel(
        "google_ai_studio", "gemini-embedding-001", "Google gemini-embedding-001"
    ),
)


def customer_embedding_model(reference: str) -> CustomerEmbeddingModel | None:
    """Look up a ``provider:model`` reference in the supported list."""
    provider, _, model = reference.partition(":")
    for item in CUSTOMER_EMBEDDING_MODELS:
        if item.provider == provider and item.model == model:
            return item
    return None


# Credential resolution runs on every model-availability check, so the policy
# lookup is cached briefly per tenant. A policy change takes effect within
# this window, or immediately for writers that call clear_customer_only_cache.
_CACHE_SECONDS = 5.0
_cache: dict[uuid.UUID, tuple[float, bool]] = {}
_cache_lock = threading.Lock()
# Bumped on every clear, so caches derived from the policy or the tenant's AI
# settings (the routing embedder's per-tenant targets) drop their entries too.
_generation = 0


def clear_customer_only_cache(tenant_id: uuid.UUID | None = None) -> None:
    global _generation
    with _cache_lock:
        _generation += 1
        if tenant_id is None:
            _cache.clear()
        else:
            _cache.pop(tenant_id, None)


def cache_generation() -> int:
    """Changes whenever a tenant's AI policy or AI settings change."""
    with _cache_lock:
        return _generation


def _cached(tenant_id: uuid.UUID, now: float) -> bool | None:
    with _cache_lock:
        cached = _cache.get(tenant_id)
    if cached is not None and now - cached[0] < _CACHE_SECONDS:
        return cached[1]
    return None


def is_customer_only(session: Session, tenant_id: uuid.UUID | None) -> bool:
    if tenant_id is None:
        return False
    now = time.monotonic()
    cached = _cached(tenant_id, now)
    if cached is not None:
        return cached
    from backend.models.tenants.tenants import Tenant
    from backend.modules.metering.ai_funding import funding_policy

    if session.get(Tenant, tenant_id) is None:
        return False
    policy = funding_policy(session, tenant_id, allow_inactive=True)
    result = policy is not None and policy.mode == "customer_only"
    with _cache_lock:
        _cache[tenant_id] = (now, result)
    return result


def ambient_customer_only_tenant(session: Session | None = None) -> uuid.UUID | None:
    """The request or job tenant when it is customer-only, else None."""
    tenant_id = get_tenant_id()
    if tenant_id is None:
        return None
    if session is not None:
        return tenant_id if is_customer_only(session, tenant_id) else None
    cached = _cached(tenant_id, time.monotonic())
    if cached is not None:
        return tenant_id if cached else None
    from backend.core.db.session import get_control_session

    with get_control_session() as control:
        return tenant_id if is_customer_only(control, tenant_id) else None


def refuse_platform_ai(capability: str, session: Session | None = None) -> None:
    """Raise before a Lodge credential is used for a customer-only tenant."""
    if ambient_customer_only_tenant(session) is not None:
        raise AINotConfiguredError(capability, not_configured_message(capability))


def tenant_model_reference(session: Session, tenant_id: uuid.UUID, key: str) -> str:
    """The tenant's ``provider:model`` choice for ``agent_model`` or ``openai_embedding_model``."""
    from backend.core.settings.tenant_store import get_tenant_override

    return str(get_tenant_override(session, tenant_id, key) or "").strip()


def not_configured_message(capability: str) -> str:
    return f"Connect your own {capability} provider in AI settings to use this feature."
