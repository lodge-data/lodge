"""Focused tests for GET /api/agent-instructions."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.auth import get_current_user
from backend.api.mcp.guidance import topic_names
from backend.api.mcp.instructions_http import router as agent_instructions_router
from backend.core.auth.base import AuthUser


def _test_client() -> TestClient:
    app = FastAPI()
    app.include_router(agent_instructions_router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: AuthUser(
        user_id="00000000-0000-4000-8000-000000000010",
        email="builder@example.com",
        display_name="Builder",
        tenant_id="00000000-0000-4000-8000-000000000001",
    )
    return TestClient(app)


def test_default_instructions_returns_available_topics_and_markdown() -> None:
    client = _test_client()
    response = client.get("/api/agent-instructions")
    assert response.status_code == 200
    body = response.json()
    assert body["topic"] is None
    assert body["available_topics"] == topic_names()
    assert "Building an app" in body["markdown"]


def test_topic_instructions_returns_requested_topic() -> None:
    client = _test_client()
    response = client.get("/api/agent-instructions", params={"topic": "apps"})
    assert response.status_code == 200
    body = response.json()
    assert body["topic"] == "apps"
    assert "@lodge/sdk" in body["markdown"]


def test_unknown_topic_returns_400() -> None:
    client = _test_client()
    response = client.get("/api/agent-instructions", params={"topic": "nonexistent_topic"})
    assert response.status_code == 400
    assert "Unknown instruction topic" in response.json()["detail"]


def test_unauthenticated_request_is_rejected() -> None:
    app = FastAPI()
    app.include_router(agent_instructions_router, prefix="/api")
    client = TestClient(app)
    response = client.get("/api/agent-instructions")
    # Without an initialized auth provider or bearer credential, access is never granted.
    assert response.status_code in (401, 403, 503)
