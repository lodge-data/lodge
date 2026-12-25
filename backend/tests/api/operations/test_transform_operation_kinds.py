from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


def test_operation_kinds_returns_only_the_code_spec(user_client: TestClient):
    response = user_client.get("/api/transforms/operation-kinds")
    assert response.status_code == 200, response.text

    specs = response.json()
    assert [spec["kind"] for spec in specs] == ["code"]

    code = specs[0]
    assert code["managed_execution"] is False
    assert code["allowed_transform_kinds"] == ["sql", "python"]
    assert "provider_status" not in code
