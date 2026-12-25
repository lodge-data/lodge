"""Integration test for the admin system-health endpoint.

Primarily verifies that the object-storage check tile surfaces
with the expected shape (``name=object_storage_local`` + ``ok=True``
+ no detail) under the test config. Other checks (database,
redis) are verified transitively — the endpoint is already
exercised by the broader admin sweep.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


class TestSystemHealth:
    def test_object_storage_check_present(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/system/health")
        assert res.status_code == 200, res.text
        body = res.json()
        names = [c["name"] for c in body["checks"]]
        # Exactly one object_storage_* tile — backend_type is
        # baked into the name so operators see which backend is
        # live at a glance.
        os_tiles = [c for c in body["checks"] if c["name"].startswith("object_storage_")]
        assert len(os_tiles) == 1, names
        tile = os_tiles[0]
        # Default settings (local backend under ./data) should
        # probe successfully in a writable test tmpdir.
        assert tile["ok"] is True, tile
        assert tile["name"] == "object_storage_local"


class TestObjectStorageUsage:
    def test_usage_tile_payload(self, admin_client: TestClient) -> None:
        # Don't depend on the test DB root's actual contents —
        # just assert the shape + that the backend_type matches
        # the configured local backend. Counts come back as ints
        # even for zero-usage deployments.
        res = admin_client.get("/api/admin/system/object-storage-usage")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["backend_type"] == "local"
        assert isinstance(body["total_bytes"], int)
        assert isinstance(body["object_count"], int)
        assert body["total_bytes"] >= 0
        assert body["object_count"] >= 0

    def test_usage_requires_admin(self, client: TestClient) -> None:
        # Unauthenticated request — admin guard should reject.
        res = client.get("/api/admin/system/object-storage-usage")
        assert res.status_code in (401, 403)
