"""MCP metadata is ready before traffic and never rebuilt on first use."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from threading import Event
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI

from backend import app_lifespan
from backend.api.mcp.protocol import tool_catalog

pytestmark = pytest.mark.unit


@pytest.fixture
def lifecycle(monkeypatch: pytest.MonkeyPatch):
    """Keep the real lifespan ordering without external startup services."""
    monkeypatch.setenv("LODGE_SKIP_STARTUP_MIGRATIONS", "1")
    monkeypatch.delenv("OAUTHLIB_INSECURE_TRANSPORT", raising=False)
    monkeypatch.setattr(app_lifespan, "session_factory", lambda: nullcontext(MagicMock()))
    for name in (
        "set_session_factory",
        "set_control_session_factory",
        "set_auth_provider",
        "set_pipeline",
        "set_research_providers",
        "configure_auth_provider",
    ):
        monkeypatch.setattr(app_lifespan, name, MagicMock())
    for path in (
        "backend.core.ops.token_usage.configure_session_factory",
        "backend.modules.transforms.metering.set_session_factory",
        "backend.core.settings.store.load_overrides",
        "backend.core.settings.store.note_overrides_loaded",
        "backend.core.llm.registry.bootstrap_seed",
        "backend.core.llm.registry.apply_seed_supplements",
        "backend.core.llm.registry.kick_initial_refresh_background",
        "backend.core.auth.bootstrap_admin.ensure_bootstrap_admin",
        "backend.modules.object_storage.factory.get_object_storage",
    ):
        monkeypatch.setattr(path, MagicMock())
    monkeypatch.setattr("backend.core.ops.checkpoint.reap_zombie_runs", lambda _: 0)
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_embedder",
        MagicMock(side_effect=RuntimeError("No embedding provider in this test")),
    )
    monkeypatch.setattr(app_lifespan.settings, "opensearch_enabled", False)
    monkeypatch.setattr(app_lifespan, "engine", MagicMock())
    monkeypatch.setattr(app_lifespan, "control_engine", MagicMock())
    return app_lifespan.lifespan


@pytest.mark.asyncio
async def test_startup_builds_catalog_without_blocking_loop_and_first_request_reuses_it(lifecycle):
    from backend.main import app as registered_app

    app = FastAPI()
    entered, release = Event(), Event()
    original_openapi = registered_app.openapi

    def slow_openapi():
        entered.set()
        if not release.wait(timeout=3):
            raise RuntimeError("Catalog generation blocked the event loop")
        return original_openapi()

    app.openapi = slow_openapi
    context = lifecycle(app)
    startup = asyncio.create_task(context.__aenter__())
    try:
        async with asyncio.timeout(2):
            while not entered.is_set():
                await asyncio.sleep(0.01)
        assert not startup.done(), "Traffic must wait for the static catalog"
        release.set()
        await startup
        catalog = app.state.lodge_mcp_tools
        assert catalog
        assert tool_catalog(app) is catalog
        app.openapi = MagicMock(side_effect=AssertionError("First use rebuilt OpenAPI"))
        assert tool_catalog(app) is catalog
    finally:
        release.set()
        await startup
        await context.__aexit__(None, None, None)


@pytest.mark.asyncio
async def test_catalog_failure_prevents_readiness(lifecycle):
    app = FastAPI()
    app.openapi = MagicMock(side_effect=ValueError("Invalid API schema"))
    with pytest.raises(ValueError, match="Invalid API schema"):
        async with lifecycle(app):
            pytest.fail("Startup accepted requests without a catalog")
