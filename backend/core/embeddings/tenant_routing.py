"""Shared embedder that serves every tenant on the right credentials.

Ingestion, search and document-vector work reuse one long-lived embedder per
process or worker loop. It holds no credential of its own. Each call resolves
the ambient tenant's embedder: a customer-only tenant's own model and key, or
the deployment model for every other tenant. Both are looked up at call time,
so a model connected after the process started is used on the next call, and
a missing one refuses with ``AINotConfiguredError`` (the app's 409) instead of
leaving search uninitialized until a restart.
"""

from __future__ import annotations

import asyncio
import hashlib
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable

from sqlmodel import Session

from backend.core.embeddings.base import BatchEmbeddingJob, EmbeddingProvider
from backend.core.llm.config import EmbeddingConfig
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.modules.metering.customer_ai import AINotConfiguredError, cache_generation

_MAX_EMBEDDERS = 256
# Each embed call would otherwise open a control session and re-resolve the
# tenant's policy, model and key. Saving AI settings or a funding policy
# invalidates the entries at once (cache_generation). Other changes, such as a
# deployment model connected in admin settings, reach running embedders within
# this window. A lookup that finds no model is never cached, so connecting one
# takes effect on the next call.
_TARGET_SECONDS = 5.0


def deployment_embedding_config(session: Session) -> EmbeddingConfig:
    """The deployment model, resolved with no tenant in scope.

    A shared embedder must never capture whichever tenant's call happened to
    resolve it. The spend gate applies at the per-tenant call, not here.
    """
    from backend.core.llm.dispatch import get_active_embedder

    with tenant_scope(None):
        return get_active_embedder(session, enforce_spend_limits=False)


def search_model_config(session: Session) -> EmbeddingConfig:
    """The ambient tenant's search model, or ``AINotConfiguredError``.

    A customer-only tenant's own model (it never falls back to the deployment
    model), else the deployment model. The one rule the shared embedder,
    the upload notice, the pending-embedding sweep and the capabilities check
    all use.
    """
    from backend.core.llm.customer_models import customer_embedding_config

    return customer_embedding_config(session) or deployment_embedding_config(session)


def search_model_connected(session: Session) -> bool:
    """Whether the ambient tenant has a search model."""
    try:
        search_model_config(session)
    except AINotConfiguredError:
        return False
    return True


class TenantRoutingEmbedder(EmbeddingProvider):
    def __init__(self, platform: Callable[[], EmbeddingProvider] | None = None) -> None:
        """``platform`` builds the deployment embedder; tests pass a fixed one.

        By default it is resolved from the deployment's embedding settings and
        raises ``EmbeddingModelMissingError`` when none exists.
        """
        self._resolve_platform = platform or self._deployment_embedder
        self._built: OrderedDict[tuple[str, ...], EmbeddingProvider] = OrderedDict()
        # Keyed by tenant. ``None`` holds the deployment embedder, shared by
        # every tenant that is not customer-only.
        self._targets: dict[uuid.UUID | None, tuple[float, int, EmbeddingProvider]] = {}
        self._lock = threading.Lock()

    def _cached(self, tenant_id: uuid.UUID | None) -> EmbeddingProvider | None:
        with self._lock:
            cached = self._targets.get(tenant_id)
        if cached is None:
            return None
        stamped, generation, target = cached
        if generation != cache_generation() or time.monotonic() - stamped >= _TARGET_SECONDS:
            return None
        return target

    def _store(
        self, tenant_id: uuid.UUID | None, generation: int, target: EmbeddingProvider
    ) -> None:
        with self._lock:
            self._targets[tenant_id] = (time.monotonic(), generation, target)
            while len(self._targets) > _MAX_EMBEDDERS:
                self._targets.pop(next(iter(self._targets)))

    def _target(self) -> EmbeddingProvider:
        tenant_id = get_tenant_id()
        return self._cached(tenant_id) or self._resolve_target(tenant_id)

    async def _target_async(self) -> EmbeddingProvider:
        tenant_id = get_tenant_id()
        cached = self._cached(tenant_id)
        if cached is not None:
            return cached
        # The lookup is blocking database work; to_thread carries the tenant
        # context into the worker thread.
        return await asyncio.to_thread(self._resolve_target, tenant_id)

    def _resolve_target(self, tenant_id: uuid.UUID | None) -> EmbeddingProvider:
        """Raises ``AINotConfiguredError`` (never cached) while there is no model."""
        from backend.core.db.session import get_control_session
        from backend.core.llm.customer_models import customer_embedding_config

        if tenant_id is None:
            return self._deployment_target()
        generation = cache_generation()
        with get_control_session() as session:
            config = customer_embedding_config(session)
        target = (
            self._deployment_target() if config is None else self._built_embedder(tenant_id, config)
        )
        self._store(tenant_id, generation, target)
        return target

    def _deployment_target(self) -> EmbeddingProvider:
        """The deployment embedder, one cache entry shared by every such tenant."""
        cached = self._cached(None)
        if cached is not None:
            return cached
        generation = cache_generation()
        target = self._resolve_platform()
        self._store(None, generation, target)
        return target

    def _deployment_embedder(self) -> EmbeddingProvider:
        from backend.core.db.session import get_control_session

        with get_control_session() as session:
            config = deployment_embedding_config(session)
        # Built after the session closes: building a client checks whether the
        # tenant is customer-only, which takes a control session of its own.
        return self._built_embedder(None, config)

    def _built_embedder(
        self, tenant_id: uuid.UUID | None, config: EmbeddingConfig
    ) -> EmbeddingProvider:
        from backend.core.embeddings.factory import build_embedding_provider

        key = (
            str(tenant_id),
            config.provider,
            config.model,
            config.base_url or "",
            hashlib.sha256(config.api_key.encode()).hexdigest(),
        )
        with self._lock:
            cached = self._built.get(key)
            if cached is not None:
                self._built.move_to_end(key)
                return cached
        built = build_embedding_provider(config)
        with self._lock:
            self._built[key] = built
            while len(self._built) > _MAX_EMBEDDERS:
                self._built.popitem(last=False)
        return built

    async def available_dimension(self) -> int | None:
        try:
            return (await self._target_async()).dimension()
        except AINotConfiguredError:
            return None

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return await (await self._target_async()).embed_texts(texts)

    async def embed_query(self, query: str) -> list[float]:
        return await (await self._target_async()).embed_query(query)

    def dimension(self) -> int:
        return self._target().dimension()

    def supports_batch(self) -> bool:
        return self._target().supports_batch()

    async def submit_batch(self, texts: list[str], custom_ids: list[str]) -> BatchEmbeddingJob:
        return await (await self._target_async()).submit_batch(texts, custom_ids)

    async def poll_batch(self, job: BatchEmbeddingJob) -> BatchEmbeddingJob:
        return await (await self._target_async()).poll_batch(job)

    async def retrieve_batch_results(self, job: BatchEmbeddingJob) -> dict[str, list[float]]:
        return await (await self._target_async()).retrieve_batch_results(job)
