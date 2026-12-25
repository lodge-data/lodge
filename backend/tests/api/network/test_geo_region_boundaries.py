"""The regions map mode's boundary sets are served by the API."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("kind", "minimum"), [("country", 200), ("state", 4000)])
def test_boundaries_are_served_whole_with_a_long_cache(
    admin_client: TestClient, kind: str, minimum: int
) -> None:
    response = admin_client.get(f"/api/network/geo/regions/{kind}")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/geo+json")
    assert "immutable" in response.headers["cache-control"]
    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert len(body["features"]) >= minimum
    first = body["features"][0]["properties"]
    assert set(first) == {"id", "name", "country"}


def test_an_unknown_boundary_set_is_a_404(admin_client: TestClient) -> None:
    assert admin_client.get("/api/network/geo/regions/planets").status_code == 404


def test_boundaries_require_a_signed_in_user(client: TestClient) -> None:
    assert client.get("/api/network/geo/regions/country").status_code == 401
