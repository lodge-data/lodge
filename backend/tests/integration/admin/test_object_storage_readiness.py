"""Integration tests for the object-storage readiness endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


class TestObjectStorageReadinessEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/dr/object-storage/readiness")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/dr/object-storage/readiness")
        assert res.status_code == 403

    def test_local_backend_reports_not_applicable(self, admin_client: TestClient) -> None:
        # The test conftest configures the local-FS backend by
        # default, so every S3-shaped gate must report
        # not_applicable. That's the safe default the endpoint
        # surfaces — operators see explicitly that the question
        # doesn't apply rather than a misleading "ok".
        res = admin_client.get("/api/admin/dr/object-storage/readiness")
        assert res.status_code == 200, res.text
        body = res.json()

        assert body["backend_type"] == "local"
        assert body["bucket"] is None
        assert body["ready"] is True  # not_applicable does not block

        names = {g["name"] for g in body["gates"]}
        assert names == {"versioning", "replication", "lifecycle", "default_encryption"}

        for g in body["gates"]:
            assert g["status"] == "not_applicable"
            assert isinstance(g["message"], str) and g["message"]
