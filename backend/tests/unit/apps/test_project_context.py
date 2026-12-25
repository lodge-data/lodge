"""Unit tests for ProjectContextMiddleware."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.middleware.project_context import (
    ProjectContextMiddleware,
    get_project_id,
)

pytestmark = pytest.mark.unit


def _app_with_probe() -> tuple[FastAPI, dict]:
    """Build a tiny FastAPI app that records the active
    project_id when each endpoint is hit. Return the app + a
    ``captured`` dict the test can inspect."""
    captured: dict[str, uuid.UUID | None] = {"pid": "unset"}  # type: ignore[assignment]
    app = FastAPI()
    app.add_middleware(ProjectContextMiddleware)

    @app.get("/projects/{project_id}/anything")
    def project_scoped(project_id: str):
        captured["pid"] = get_project_id()
        return {"ok": True}

    @app.get("/api/projects/{project_id}/workspace")
    def api_project_scoped(project_id: str):
        captured["pid"] = get_project_id()
        return {"ok": True}

    @app.get("/api/assets/search")
    def query_scoped():
        captured["pid"] = get_project_id()
        return {"ok": True}

    @app.get("/health")
    def unscoped():
        captured["pid"] = get_project_id()
        return {"ok": True}

    return app, captured


class TestProjectContextMiddleware:
    def test_path_match_sets_project_id(self) -> None:
        app, captured = _app_with_probe()
        pid = uuid.uuid4()
        client = TestClient(app)
        res = client.get(f"/projects/{pid}/anything")
        assert res.status_code == 200
        assert captured["pid"] == pid

    def test_api_prefix_path_match(self) -> None:
        app, captured = _app_with_probe()
        pid = uuid.uuid4()
        client = TestClient(app)
        res = client.get(f"/api/projects/{pid}/workspace")
        assert res.status_code == 200
        assert captured["pid"] == pid

    def test_query_param_fallback(self) -> None:
        app, captured = _app_with_probe()
        pid = uuid.uuid4()
        client = TestClient(app)
        res = client.get(f"/api/assets/search?project_id={pid}")
        assert res.status_code == 200
        assert captured["pid"] == pid

    def test_path_wins_over_query(self) -> None:
        """If both path + query carry a project_id, path wins.
        A URL like /projects/A/x?project_id=B is unambiguously
        scoped to A."""
        app, captured = _app_with_probe()
        pid_a = uuid.uuid4()
        pid_b = uuid.uuid4()
        client = TestClient(app)
        res = client.get(f"/projects/{pid_a}/anything?project_id={pid_b}")
        assert res.status_code == 200
        assert captured["pid"] == pid_a

    def test_unscoped_request_leaves_none(self) -> None:
        app, captured = _app_with_probe()
        client = TestClient(app)
        res = client.get("/health")
        assert res.status_code == 200
        assert captured["pid"] is None

    def test_malformed_uuid_ignored(self) -> None:
        """A non-UUID path segment must not crash — it just
        doesn't match the regex, so the contextvar stays None."""
        app, captured = _app_with_probe()
        client = TestClient(app)
        # The route accepts any string; the middleware regex
        # rejects non-UUIDs.
        res = client.get("/projects/not-a-uuid/anything")
        assert res.status_code == 200
        assert captured["pid"] is None

    def test_contextvar_reset_after_request(self) -> None:
        """Contextvar must NOT leak between requests."""
        app, captured = _app_with_probe()
        pid = uuid.uuid4()
        client = TestClient(app)
        client.get(f"/projects/{pid}/anything")
        assert captured["pid"] == pid
        # Second unscoped request must see None, not the prior pid.
        client.get("/health")
        assert captured["pid"] is None

    def test_malformed_query_uuid_ignored(self) -> None:
        app, captured = _app_with_probe()
        client = TestClient(app)
        res = client.get("/api/assets/search?project_id=not-a-uuid")
        assert res.status_code == 200
        assert captured["pid"] is None
