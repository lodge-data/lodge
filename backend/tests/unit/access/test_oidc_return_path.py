"""Sign-in returns to the requested workflow without accepting external redirects."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from backend.enterprise.api import oidc

pytestmark = pytest.mark.unit


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(oidc, "_require_sso_entitlement", lambda: None)
    async def _lodge_host(request):
        return None, None

    monkeypatch.setattr(oidc, "_resolve_tenant_from_request", _lodge_host)
    provider = SimpleNamespace(
        authorize_redirect=AsyncMock(
            return_value=RedirectResponse("https://identity.example/sign-in")
        ),
        handle_callback=AsyncMock(
            return_value=SimpleNamespace(access_token="test-access", refresh_token="test-refresh")
        ),
    )
    monkeypatch.setattr(oidc, "_oidc_provider", provider)
    monkeypatch.setattr(oidc.settings, "frontend_url", "https://lodge.example")
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-session-only")
    app.include_router(oidc.router)
    with TestClient(app) as http:
        yield http


@pytest.mark.parametrize("action", ["connect", "disconnect"])
def test_sign_in_returns_to_connection_workflow(client, action):
    path = f"/connections/quickbooks/{action}/project-id"
    response = client.get("/auth/oidc/authorize", params={"next": path}, follow_redirects=False)
    assert response.status_code == 307
    response = client.get("/auth/oidc/callback", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"https://lodge.example{path}"
    assert "access_token=" in response.headers["set-cookie"]
    response = client.get("/auth/oidc/callback", follow_redirects=False)
    assert response.headers["location"] == "https://lodge.example"


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.example",
        "//evil.example",
        "/\\evil.example",
        "/%2fevil.example",
        "/%5cevil.example",
        # Browsers drop tabs and newlines, turning these into //evil.example.
        "/\t/evil.example",
        "/%0a/evil.example",
        "/%09/evil.example",
    ],
)
def test_authorize_rejects_external_return_paths(client, path):
    response = client.get("/auth/oidc/authorize", params={"next": path}, follow_redirects=False)
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid return path"


def test_default_sign_in_returns_home(client):
    client.get("/auth/oidc/authorize", follow_redirects=False)
    response = client.get("/auth/oidc/callback", follow_redirects=False)
    assert response.headers["location"] == "https://lodge.example"
