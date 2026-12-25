from types import SimpleNamespace

import httpx

from backend.api.workspaces import address_search


def test_search_preserves_geojson_coordinate_order_and_filters_invalid_results(monkeypatch):
    monkeypatch.setattr(
        address_search,
        "_credential",
        lambda: SimpleNamespace(get_token=lambda scope: SimpleNamespace(token="fake-maps-token")),
    )
    valid = {
        "geometry": {"type": "Point", "coordinates": [-122.3, 47.6]},
        "properties": {"address": {"formattedAddress": "Seattle, WA"}},
    }

    def maps_get(url, **kwargs):
        assert url == "https://atlas.microsoft.com/geocode"
        assert kwargs["params"]["query"] == "Seattle & nearby"
        assert kwargs["follow_redirects"] is False
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"features": [valid, valid, {"geometry": {"type": "Point", "coordinates": []}}]},
        )

    monkeypatch.setattr(address_search.httpx, "get", maps_get)
    assert [
        result.model_dump() for result in address_search._search_addresses("Seattle & nearby")
    ] == [{"label": "Seattle, WA", "latitude": 47.6, "longitude": -122.3}]
