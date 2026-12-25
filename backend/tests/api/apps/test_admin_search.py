"""Tests for /api/admin/search endpoints.

The reindex endpoint's row-walking is covered by
backend/tests/unit/apps/test_search_reindex.py — these cover the API
shape: status response, bootstrap-on-reindex, non-admin gate.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


class TestStatusEndpoint:
    def test_disabled_state(self, admin_client: TestClient, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "opensearch_enabled", False)
        response = admin_client.get("/api/admin/search/status")
        assert response.status_code == 200
        body = response.json()
        assert body["enabled"] is False
        assert body["reachable"] is False
        # Known kinds should still be populated — it's the registered
        # enum, not a cluster probe.
        assert isinstance(body["known_kinds"], list)
        assert "document" in body["known_kinds"]
        assert "entity" in body["known_kinds"]

    def test_enabled_but_unreachable(self, admin_client: TestClient, monkeypatch):
        import backend.api.admin.data_assets.search as admin_search
        from backend.config import settings

        monkeypatch.setattr(settings, "opensearch_enabled", True)

        # Client helper returns a sentinel so the endpoint treats the
        # client as present, but our ping stub says no. Patch on the
        # admin_search module since it imported the names at load time.
        monkeypatch.setattr(admin_search, "get_search_client", lambda: object())
        monkeypatch.setattr(admin_search, "ping", lambda: False)

        response = admin_client.get("/api/admin/search/status")
        assert response.status_code == 200
        body = response.json()
        assert body["enabled"] is True
        assert body["reachable"] is False

    def test_non_admin_blocked(self, user_client: TestClient):
        response = user_client.get("/api/admin/search/status")
        assert response.status_code in (401, 403)


class TestReindexBootstrap:
    def test_reindex_calls_ensure_indices_when_client_present(
        self, admin_client: TestClient, monkeypatch
    ):
        import backend.api.admin.data_assets.search as admin_search
        from backend.modules.search.reindex import ReindexResult

        ensure_calls = {"n": 0}

        def _spy_ensure(client):
            ensure_calls["n"] += 1
            return None

        monkeypatch.setattr(admin_search, "ensure_indices", _spy_ensure)
        # Present-but-stubbed client so the endpoint believes search is
        # available. Patch on admin_search (the import site) so the
        # endpoint actually consumes the stub.
        monkeypatch.setattr(admin_search, "get_search_client", lambda: object())
        monkeypatch.setattr(
            admin_search,
            "reindex_all",
            lambda session, client, only_kinds=None, tenant_id=None: ReindexResult(per_kind=()),
        )

        response = admin_client.post("/api/admin/search/reindex", json={})
        assert response.status_code == 200
        assert ensure_calls["n"] == 1

    def test_reindex_skips_ensure_when_client_absent(self, admin_client: TestClient, monkeypatch):
        import backend.api.admin.data_assets.search as admin_search
        from backend.modules.search.reindex import ReindexResult

        ensure_calls = {"n": 0}

        def _spy_ensure(client):
            ensure_calls["n"] += 1
            return None

        monkeypatch.setattr(admin_search, "ensure_indices", _spy_ensure)
        monkeypatch.setattr(admin_search, "get_search_client", lambda: None)
        monkeypatch.setattr(
            admin_search,
            "reindex_all",
            lambda session, client, only_kinds=None, tenant_id=None: ReindexResult(per_kind=()),
        )

        response = admin_client.post("/api/admin/search/reindex", json={})
        assert response.status_code == 200
        assert ensure_calls["n"] == 0

    def test_non_admin_blocked(self, user_client: TestClient):
        response = user_client.post("/api/admin/search/reindex", json={})
        assert response.status_code in (401, 403)
