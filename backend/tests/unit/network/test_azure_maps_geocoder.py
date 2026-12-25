from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from backend.modules.managed_pipelines.enrichment_providers import (
    AZURE_MAPS_TOKEN_SCOPE,
    AzureMapsGeocoder,
    EnrichmentAuthError,
    EnrichmentProviderError,
    GeocodeResult,
    NominatimGeocoder,
)


class _Credential:
    def __init__(self) -> None:
        self.scopes: list[str] = []

    def get_token(self, scope: str) -> SimpleNamespace:
        self.scopes.append(scope)
        return SimpleNamespace(token="test-token")


def test_azure_maps_uses_entra_and_batch_endpoint(respx_mock) -> None:
    route = respx_mock.post("https://atlas.test/geocode:batch").mock(
        return_value=httpx.Response(
            200,
            json={
                "batchItems": [
                    {
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [121.5009231, 25.0715277],
                                },
                                "properties": {
                                    "type": "PointOfInterest",
                                    "confidence": "High",
                                    "matchCodes": ["Good"],
                                    "address": {"formattedAddress": "光榮國小, 新北市"},
                                },
                            }
                        ],
                    },
                    {"type": "FeatureCollection", "features": []},
                ]
            },
        )
    )
    credential = _Credential()
    geocoder = AzureMapsGeocoder(
        client_id="maps-client-id",
        api_url="https://atlas.test",
        credential=credential,
    )

    outcomes = geocoder.geocode_batch(["光榮國小 新北市", "missing school"])

    assert outcomes["光榮國小 新北市"] == GeocodeResult(
        latitude=25.0715277,
        longitude=121.5009231,
        display_name="光榮國小, 新北市",
    )
    assert outcomes["missing school"] is None
    assert credential.scopes == [AZURE_MAPS_TOKEN_SCOPE]
    request = route.calls[0].request
    assert request.headers["authorization"] == "Bearer test-token"
    assert request.headers["x-ms-client-id"] == "maps-client-id"
    assert request.url.params["api-version"] == "2025-01-01"
    assert request.read()
    assert route.call_count == 1
    assert geocoder.cache_contract["quality_gate"] == "high-confidence-direct-v2"


@pytest.mark.parametrize("result_type", ["Municipality", "AdminDivision1"])
def test_azure_maps_accepts_direct_high_confidence_geographic_areas(
    respx_mock,
    result_type: str,
) -> None:
    respx_mock.post("https://atlas.test/geocode:batch").mock(
        return_value=httpx.Response(
            200,
            json={
                "batchItems": [
                    {
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [-88.8412, 42.2639],
                                },
                                "properties": {
                                    "type": result_type,
                                    "confidence": "High",
                                    "matchCodes": ["Good"],
                                    "address": {
                                        "formattedAddress": (
                                            "Belvidere, Illinois, United States"
                                        )
                                    },
                                },
                            }
                        ],
                    }
                ]
            },
        )
    )
    geocoder = AzureMapsGeocoder(
        client_id="maps-client-id",
        api_url="https://atlas.test",
        credential=_Credential(),
    )

    outcome = geocoder.geocode_batch(["Belvidere, Illinois, United States"])

    assert outcome["Belvidere, Illinois, United States"] == GeocodeResult(
        latitude=42.2639,
        longitude=-88.8412,
        display_name="Belvidere, Illinois, United States",
    )


@pytest.mark.parametrize(
    ("result_type", "confidence", "match_codes"),
    [
        ("AdminDivision1", "Medium", []),
        ("Address", "High", ["UpHierarchy"]),
        ("Address", "Medium", ["Good"]),
    ],
)
def test_azure_maps_rejects_imprecise_fallbacks(
    respx_mock,
    result_type: str,
    confidence: str,
    match_codes: list[str],
) -> None:
    respx_mock.post("https://atlas.test/geocode:batch").mock(
        return_value=httpx.Response(
            200,
            json={
                "batchItems": [
                    {
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [121.4734, 24.9706],
                                },
                                "properties": {
                                    "type": result_type,
                                    "confidence": confidence,
                                    "matchCodes": match_codes,
                                    "address": {"formattedAddress": "New Taipei City"},
                                },
                            }
                        ],
                    }
                ]
            },
        )
    )
    geocoder = AzureMapsGeocoder(
        client_id="maps-client-id",
        api_url="https://atlas.test",
        credential=_Credential(),
    )

    assert geocoder.geocode_batch(["school New Taipei City"])["school New Taipei City"] is None


def test_azure_maps_rejects_missing_account_client_id() -> None:
    with pytest.raises(EnrichmentAuthError, match="client ID"):
        AzureMapsGeocoder(client_id="", credential=_Credential())


def test_azure_maps_rejects_more_than_one_batch() -> None:
    geocoder = AzureMapsGeocoder(
        client_id="maps-client-id",
        api_url="https://atlas.test",
        credential=_Credential(),
    )

    with pytest.raises(ValueError, match="at most 100"):
        geocoder.geocode_batch([f"query-{index}" for index in range(101)])


def test_nominatim_batch_returns_each_outcome(monkeypatch) -> None:
    geocoder = NominatimGeocoder()
    expected = GeocodeResult(25.0, 121.5, "Taipei")

    def geocode(query: str) -> GeocodeResult | None:
        return expected if query == "Taipei" else None

    monkeypatch.setattr(geocoder, "geocode", geocode)

    assert geocoder.geocode_batch(["Taipei", "missing"]) == {
        "Taipei": expected,
        "missing": None,
    }


def test_azure_maps_surfaces_per_item_error(respx_mock) -> None:
    respx_mock.post("https://atlas.test/geocode:batch").mock(
        return_value=httpx.Response(
            200,
            json={"batchItems": [{"error": {"message": "bad query"}}]},
        )
    )
    geocoder = AzureMapsGeocoder(
        client_id="maps-client-id",
        api_url="https://atlas.test",
        credential=_Credential(),
    )

    outcome = geocoder.geocode_batch(["bad"])["bad"]

    assert isinstance(outcome, EnrichmentProviderError)
    assert str(outcome) == "bad query"


def test_azure_maps_isolates_malformed_item(respx_mock) -> None:
    respx_mock.post("https://atlas.test/geocode:batch").mock(
        return_value=httpx.Response(
            200,
            json={
                "batchItems": [
                    {"type": "FeatureCollection", "features": [{}]},
                    {"type": "FeatureCollection", "features": []},
                ]
            },
        )
    )
    geocoder = AzureMapsGeocoder(
        client_id="maps-client-id",
        api_url="https://atlas.test",
        credential=_Credential(),
    )

    outcomes = geocoder.geocode_batch(["bad", "missing"])

    assert isinstance(outcomes["bad"], EnrichmentProviderError)
    assert outcomes["missing"] is None


def test_azure_maps_fails_loud_on_managed_identity_rejection(respx_mock) -> None:
    respx_mock.post("https://atlas.test/geocode:batch").mock(return_value=httpx.Response(403))
    geocoder = AzureMapsGeocoder(
        client_id="maps-client-id",
        api_url="https://atlas.test",
        credential=_Credential(),
    )

    with pytest.raises(EnrichmentAuthError, match="HTTP 403"):
        geocoder.geocode_batch(["Taipei"])
