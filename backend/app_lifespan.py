"""FastAPI lifespan startup and shutdown wiring."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from backend.api.auth import set_auth_provider
from backend.api.deps import set_session_factory
from backend.api.documents.upload import set_pipeline
from backend.api.mcp.protocol import tool_catalog
from backend.api.research.router import set_research_providers
from backend.api.research.run_manager import run_manager
from backend.api.search import set_search_providers
from backend.app_database import (
    control_engine,
    control_session_factory,
    engine,
    run_migrations,
    session_factory,
)
from backend.config import settings
from backend.core.db.session import set_control_session_factory
from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder
from backend.core.enterprise_hooks import configure_auth_provider
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.observability.stall_watchdog import running_stall_watchdog
from backend.core.vectors.pgvector import PgVectorStore

logger = logging.getLogger("lodge")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ``secret_key`` is validated at ``Settings()`` instantiation by
    # the field_validator in ``backend.config`` — runs unconditionally
    # (debug or not), before any token is ever signed. The previous
    # debug-gated guard here let a staging deploy with ``debug=True``
    # boot with an empty key and forgeable JWTs.
    if not settings.debug and os.environ.get("OAUTHLIB_INSECURE_TRANSPORT") == "1":
        raise RuntimeError("OAUTHLIB_INSECURE_TRANSPORT=1 must not be set in production")

    # The plan gates read per-process settings, so a container missing
    # LODGE_DEPLOYMENT_PLAN silently serves the Enterprise surface set.
    # Log the resolved plan so env drift between services is visible.
    logger.info("Starting %s (deployment plan: %s)", settings.app_name, settings.deployment_plan)

    # Run Alembic migrations on startup. Local dev databases can be
    # stamped by a different branch while the schema itself is already
    # usable; let operators skip startup migrations for that case
    # instead of blocking API boot on an unknown future revision.
    if os.environ.get("LODGE_SKIP_STARTUP_MIGRATIONS") == "1":
        logger.warning("Skipping startup database migrations")
    else:
        run_migrations()
        logger.info("Database migrations applied")

    set_session_factory(session_factory)
    set_control_session_factory(control_session_factory)

    # Register the control factory with the token-usage background helper
    # so LLM call sites in the ingestion worker / research pipeline can
    # meter their usage without threading a session through (the control
    # pool: see ``get_control_session``).
    from backend.core.ops.token_usage import (
        configure_session_factory as configure_usage_session_factory,
    )

    configure_usage_session_factory(control_session_factory)

    # Wire the control factory into the transforms metering
    # module so the executors' isolated-session writes (recorded on
    # both success and error paths in their finally blocks) survive
    # an outer endpoint rollback.
    from backend.modules.transforms.metering import (
        set_session_factory as set_transforms_metering_factory,
    )

    set_transforms_metering_factory(control_session_factory)

    # Apply persisted settings overrides from the system_settings table
    # to the in-process settings object so subsequent imports see them.
    try:
        from backend.core.settings.store import load_overrides, note_overrides_loaded

        with session_factory() as session:
            load_overrides(session)
            note_overrides_loaded(session)
    except Exception:
        logger.exception("Failed to load settings overrides from DB")

    # Seed the model registry on first boot so dropdowns aren't empty,
    # apply any seed supplements so existing installs pick up models we
    # added since their last deploy, then kick off a background catalog
    # refresh so operators see the full current catalog without having
    # to click "Refresh catalog". The refresh runs in a daemon thread,
    # never blocks startup, and falls back to the curated seed if
    # GitHub is unreachable.
    try:
        from backend.core.llm.registry import (
            apply_seed_supplements,
            bootstrap_seed,
            kick_initial_refresh_background,
        )

        with session_factory() as session:
            bootstrap_seed(session)
            apply_seed_supplements(session)
        kick_initial_refresh_background(session_factory)
    except Exception:
        logger.exception("Model registry seed failed")

    # First-admin bootstrap for fresh deployments (no-op unless
    # LODGE_BOOTSTRAP_ADMIN_EMAIL is set and no active admin exists).
    try:
        from backend.core.auth.bootstrap_admin import ensure_bootstrap_admin

        with session_factory() as session:
            ensure_bootstrap_admin(session)
    except Exception:
        logger.exception("Bootstrap admin provisioning failed")

    try:
        from backend.core.auth.initial_setup import log_setup_link

        with session_factory() as session:
            log_setup_link(session)
    except Exception:
        logger.exception("First-run setup link unavailable")

    # Sweep zombie pipeline runs from prior crashes (workers that died
    # between checkpoints leave 'running' rows that nothing can clean up).
    try:
        from backend.core.ops.checkpoint import reap_zombie_runs

        with session_factory() as session:
            reaped = reap_zombie_runs(session)
            if reaped > 0:
                logger.warning("Reaped %d zombie pipeline runs on startup", reaped)
    except Exception:
        logger.exception("Startup zombie reaper failed")

    # OpenSearch index bootstrap. Idempotent + fail-open per index, so a
    # transient cluster blip at boot doesn't block api startup — the
    # admin reindex endpoint also calls this before walking rows, which
    # means a first-time cluster flipped on at runtime still recovers
    # on the next operator click.
    try:
        if settings.opensearch_enabled:
            from backend.core.clients.search import get_search_client
            from backend.modules.search.bootstrap import ensure_indices

            client = get_search_client()
            if client is not None:
                ensure_indices(client)
    except Exception:
        logger.exception("OpenSearch index bootstrap failed")

    auth_provider = configure_auth_provider(
        session_factory=session_factory,
        logger=logger,
    )
    set_auth_provider(auth_provider)

    object_storage = None
    try:
        from backend.modules.object_storage.factory import get_object_storage

        object_storage = get_object_storage()
    except Exception:
        logger.warning(
            "Object-storage backend unavailable; file uploads will fail until "
            "source-blob persistence is restored.",
            exc_info=True,
        )
    # One embedder shared by every tenant. It resolves each call's search model
    # (the tenant's own, or the deployment's) at call time, so a model connected
    # after boot works without a restart and a missing one is refused per call.
    embedder = TenantRoutingEmbedder()
    vectors = PgVectorStore(connection_string=settings.pgvector_connection_string)
    set_pipeline(
        IngestionPipeline(
            embedder=embedder,
            vectors=vectors,
            session_factory=session_factory,
            object_storage=object_storage,
        )
    )
    # RAG answers resolve the requesting tenant's own agent model per call.
    set_search_providers(embedder, vectors)
    set_research_providers(embedder, vectors, session_factory)

    logger.info("Providers initialized")

    from backend.modules.analytics import configure_analytics

    if configure_analytics():
        logger.info("PostHog analytics enabled")

    # Build static API metadata before accepting traffic. A cold MCP request
    # otherwise blocks this process's event loop while generating OpenAPI.
    await run_in_threadpool(tool_catalog, app)

    # Logs every thread's stack when this process's event loop blocks or its
    # sync-handler thread pool stays exhausted (docs/operations/api-stalls.md).
    async with running_stall_watchdog():
        yield

    # A turn still running is saved here and carried on by the agent worker.
    await run_manager.shutdown()

    from backend.modules.analytics.client import shutdown as shutdown_analytics

    shutdown_analytics()
    engine.dispose()
    control_engine.dispose()
    logger.info("Shutdown complete")
