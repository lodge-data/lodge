"""A long model-history read must not stall other requests on the API worker."""

import asyncio
import threading
import time
import uuid
from contextlib import nullcontext

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from backend.api.auth import get_current_user
from backend.api.modeling import card_routes, routes
from backend.core.auth.base import AuthUser
from backend.core.auth.request_identity import verified_http_caller, verified_http_caller_scope
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    in_http_request,
    principal_scope,
    request_principal_scope,
)
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope


@pytest.mark.parametrize(
    ("suffix", "module"),
    [
        ("runs?available_only=true", routes),
        ("versions?available_only=true", routes),
        ("releases?available_only=true", routes),
        ("model-card", card_routes),
        ("model-cards", card_routes),
    ],
)
def test_slow_model_read_does_not_block_other_requests(monkeypatch, suffix, module):
    tenant_id, actor_id, model_id = (uuid.uuid4() for _ in range(3))
    actor = AuthUser(user_id=str(actor_id), email="operator@example.test", display_name="Operator")
    principal = AccessPrincipal("user", str(actor_id))
    entered, release = threading.Event(), threading.Event()
    observed = []

    def slow_model(*_args, **_kwargs):
        observed.append(
            (get_access_principal(), get_tenant_id(), verified_http_caller(), in_http_request())
        )
        entered.set()
        release.wait(timeout=2)
        raise HTTPException(status_code=404, detail="fixture")

    monkeypatch.setattr(module, "get_session", lambda: nullcontext(object()))
    monkeypatch.setattr(module, "_model_or_404", slow_model)
    app = FastAPI()
    app.dependency_overrides[get_current_user] = lambda: actor

    @app.middleware("http")
    async def scoped(request, call_next):
        with (
            request_principal_scope(),
            principal_scope(principal),
            verified_http_caller_scope(actor),
            tenant_scope(tenant_id),
        ):
            return await call_next(request)

    @app.get("/ready")
    async def ready():
        return {"ready": True}

    app.include_router(routes.router)
    app.include_router(card_routes.router)

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            started = time.monotonic()
            read = asyncio.create_task(client.get(f"/models/{model_id}/{suffix}"))
            try:
                while not entered.is_set() and time.monotonic() - started < 1:
                    await asyncio.sleep(0.01)
                assert entered.is_set()
                response = await client.get("/ready")
                assert response.status_code == 200
                assert time.monotonic() - started < 1.5
                assert observed == [(principal, tenant_id, actor, True)]
            finally:
                release.set()
                assert (await read).status_code == 404

    asyncio.run(exercise())
