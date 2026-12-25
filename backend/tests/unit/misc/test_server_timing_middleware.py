from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.middleware.server_timing import ServerTimingMiddleware, carries_server_timing

UUID = "a0000105-0000-4000-9000-000000000105"


@pytest.mark.parametrize(
    "path",
    [
        "/api/ontology/entities/page",
        f"/api/ontology/entities/{UUID}",
        "/api/network/graph",
        "/api/search/assets",
        f"/api/projects/{UUID}/ontology/effective",
        f"/api/projects/{UUID}/files/{UUID}/content",
        f"/api/app-workspaces/{UUID}/timings",
        "/api/public-apps/exapp_0bb4a92b/ontology/relationships",
        "/api/public-apps/exapp_0bb4a92b/ontology/operational-runtime",
        "/api/public-apps/exapp_0bb4a92b/network/graph",
        f"/api/public-apps/exapp_0bb4a92b/documents/{UUID}/pages/1",
        f"/api/public-apps/exapp_0bb4a92b/projects/{UUID}/ontology/effective",
        "/api/public-apps/exapp_0bb4a92b/admin/entity-types",
        "/api/public-apps/exapp_0bb4a92b/value-source",
    ],
)
def test_app_data_routes_carry_the_header(path: str) -> None:
    assert carries_server_timing(path)


@pytest.mark.parametrize(
    "path",
    [
        "/api/auth/login",
        "/api/auth/refresh",
        "/api/admin/tenants",
        "/api/users/me",
        f"/api/projects/{UUID}/secrets",
        "/api/search/assets/extra",
        "/healthz/ready",
        "/api/public-apps/exapp_0bb4a92b",
        "/api/public-apps/exapp_0bb4a92b/viewer",
        "/api/public-apps/exapp_0bb4a92b/guest/session",
        "/api/public-apps/exapp_0bb4a92b/guest/sign-in-link",
        "/api/public-apps/sessions",
    ],
)
def test_other_routes_never_expose_a_timing(path: str) -> None:
    assert not carries_server_timing(path)


def test_header_is_a_single_duration_and_nothing_else() -> None:
    app = FastAPI()
    app.add_middleware(ServerTimingMiddleware)

    @app.get("/api/ontology/entities/page")
    def page() -> dict:
        return {"ok": True}

    @app.get("/api/auth/login")
    def login() -> dict:
        return {"ok": True}

    client = TestClient(app)
    timed = client.get("/api/ontology/entities/page", params={"q": "secret-name"})
    value = timed.headers["server-timing"]
    assert value.startswith("total;dur=")
    assert "," not in value
    assert "secret-name" not in value
    assert float(value.removeprefix("total;dur=")) >= 0
    assert "server-timing" not in client.get("/api/auth/login").headers


def test_error_responses_are_timed_too() -> None:
    app = FastAPI()
    app.add_middleware(ServerTimingMiddleware)
    missing = TestClient(app).get("/api/ontology/entities/page")
    assert missing.status_code == 404
    assert missing.headers["server-timing"].startswith("total;dur=")


def test_the_production_app_installs_it_outermost() -> None:
    from backend.main import app

    assert app.user_middleware[0].cls is ServerTimingMiddleware, (
        "the last middleware added is the outermost, so the figure covers all the others"
    )
