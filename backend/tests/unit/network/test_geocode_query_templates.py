from __future__ import annotations

import pytest

from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.modules.managed_pipelines.enrichment_providers import GeocodeResult
from backend.modules.managed_pipelines.nodes.registry import list_node_definitions
from backend.tests.unit.misc.test_enrichment_nodes import (  # noqa: F401 -- register pytest fixture
    _dispatch,
    _FakeGeocoder,
    fake_geocoder,
    readable_upstream,
)


def test_geocode_query_template_is_registered() -> None:
    definitions = {definition.key: definition for definition in list_node_definitions()}
    geocode = definitions["enrich:geocode"]

    assert "query_template" in geocode.optional_config
    assert "query_template" in geocode.draft_config_schema["properties"]


@pytest.mark.usefixtures("fake_geocoder")
def test_geocode_query_template_combines_available_location_fields() -> None:
    query = "North Clinic Chicago"
    _FakeGeocoder.calls = []
    _FakeGeocoder.error_queries = set()
    _FakeGeocoder.results = {
        query: GeocodeResult(
            latitude=41.8781,
            longitude=-87.6298,
            display_name="North Clinic, Chicago, Illinois, United States",
        )
    }
    run_node = _dispatch(
        ManagedPipelineNodeType.GEOCODE.value,
        {"query_template": "{school_name} {city}"},
        [
            {
                "school_name": "North Clinic",
                "city": "Chicago",
                "address": "100 Example Street",
            }
        ],
    )

    assert _FakeGeocoder.calls == [query]
    row = run_node.output_assets[0]["rows"][0]
    assert row["geo_latitude"] == 41.8781
    assert row["geo_longitude"] == -87.6298
    assert run_node.counts["geocoded"] == 1
