"""Tests for /api/connectors/types — the schema-driven type listing endpoint.

The endpoint surfaces every registered Source's `ConfigSpec` so the
admin UI can render type-aware "Add connector" forms. The tests
here lock down:

- Auth gating (anonymous = 401)
- All currently-registered types appear in the listing
- Each spec satisfies the constrained JSON Schema subset documented
  in `spec.py` (so future sources don't sneak in features the form
  generator can't render)
- Single-type lookup works and returns 404 for unknown types
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.core.connectors.sources.firecrawl import FIRECRAWL_DEFAULT_BASE_URL
from backend.core.connectors.sources.spec import SECRET_MARKER

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


# JSON Schema features the SchemaForm renderer accepts.
# Anything else fails the validator below — the test fails loudly so
# the source author knows to either reshape their spec or extend the
# renderer first.
_ALLOWED_TYPES = {"string", "number", "integer", "boolean", "object", "array"}
_ALLOWED_STRING_FORMATS = {"email", "date", "uri", "password", "textarea"}
_ALLOWED_KEYS_OBJECT = {
    "type",
    "title",
    "description",
    "properties",
    "required",
    "default",
}
_ALLOWED_KEYS_FIELD = {
    "type",
    "title",
    "description",
    "default",
    "format",
    "enum",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "items",
    "x-lodge-ui",
    SECRET_MARKER,
    # nested objects are allowed one level deep — they get the same
    # validator recursively, so `properties` and `required` show up here.
    "properties",
    "required",
    "x-lodge-ui",
}


def _validate_field(field_name: str, schema: dict[str, Any], depth: int = 0) -> None:
    """Recursively check a field schema against the allowed subset."""
    assert depth <= 1, (
        f"{field_name}: nested objects are allowed one level deep only (depth={depth})"
    )
    field_type = schema.get("type")
    assert field_type in _ALLOWED_TYPES, (
        f"{field_name}: type={field_type!r} not in allowed set {_ALLOWED_TYPES}"
    )
    extra_keys = set(schema.keys()) - _ALLOWED_KEYS_FIELD
    assert not extra_keys, f"{field_name}: unsupported schema keys {extra_keys}"

    if field_type == "string" and "format" in schema:
        assert schema["format"] in _ALLOWED_STRING_FORMATS, (
            f"{field_name}: format={schema['format']!r} not allowed"
        )
    if field_type == "array":
        items = schema.get("items")
        assert items is not None, f"{field_name}: array fields must declare items"
        assert items.get("type") == "string", f"{field_name}: only arrays of strings are renderable"
    if field_type == "object":
        for sub_name, sub_schema in (schema.get("properties") or {}).items():
            _validate_field(f"{field_name}.{sub_name}", sub_schema, depth=depth + 1)


def _validate_top_level_schema(label: str, schema: dict[str, Any]) -> None:
    """Validate a config_schema or credentials_schema dict."""
    assert schema.get("type") == "object", f"{label}: top level must be type=object"
    extra_keys = set(schema.keys()) - _ALLOWED_KEYS_OBJECT
    assert not extra_keys, f"{label}: unsupported top-level keys {extra_keys}"
    for field_name, field_schema in (schema.get("properties") or {}).items():
        _validate_field(f"{label}.{field_name}", field_schema, depth=0)


class TestConnectorTypesEndpoint:
    def test_unauthenticated_request_is_rejected(self, client: TestClient):
        response = client.get("/api/connectors/types")
        assert response.status_code in (401, 403)

    def test_signed_in_member_reads_the_catalog(self, user_client: TestClient):
        # Any project member may create a connector through POST /api/connectors,
        # which validates against these specs, so the catalog is its documentation.
        response = user_client.get("/api/connectors/types")
        assert response.status_code == 200

    def test_anonymous_request_is_rejected(self, client: TestClient):
        assert client.get("/api/connectors/types").status_code == 401

    def test_listing_returns_all_registered_types(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types")
        assert response.status_code == 200
        body = response.json()
        types = {entry["connector_type"] for entry in body}
        assert "google_drive" in types
        assert "onedrive" in types
        assert "arxiv" in types
        assert "coinbase_market_data" in types
        assert "hyperliquid_market_data" in types
        assert "coingecko" in types
        assert "college_football_data" in types
        assert "college_basketball_data" in types
        assert "firecrawl" in types
        assert "courtlistener_recap" in types
        assert "yahoo_finance" in types
        assert "yahoo_finance_live_market_data" in types
        assert "icloud_contacts" in types
        assert "openalex" in types
        assert "openfda" in types
        assert "postgres_readonly" in types
        assert {"jira", "asana", "slack"} <= types

    def test_get_single_type_drive(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/google_drive")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "google_drive"
        assert body["display_name"] == "Google Drive"
        assert body["supports_oauth"] is True

    def test_get_single_type_onedrive(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/onedrive")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "onedrive"
        assert body["supports_oauth"] is True

    def test_azure_blob_lists_available_codex_vision_models(
        self, admin_client: TestClient, monkeypatch
    ):
        monkeypatch.setattr(
            "backend.api.connectors.types.available_codex_vision_model_ids",
            lambda session: ["gpt-5.4-mini", "gpt-5.5"],
        )

        response = admin_client.get("/api/connectors/types/azure_blob")

        assert response.status_code == 200
        model = response.json()["config_schema"]["properties"]["document_extraction"]["properties"][
            "model"
        ]
        assert model["enum"] == ["auto", "gpt-5.4-mini", "gpt-5.5"]

    def test_get_single_type_postgres(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/postgres_readonly")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "postgres_readonly"
        assert body["supports_oauth"] is False
        # The password field must be marked secret so the form
        # renderer knows to mask it.
        password = body["credentials_schema"]["properties"]["password"]
        assert password.get(SECRET_MARKER) is True

    def test_get_single_type_openalex(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/openalex")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "openalex"
        assert body["display_name"] == "OpenAlex"
        assert body["supports_oauth"] is False
        assert body["credentials_schema"]["properties"] == {}

    def test_get_single_type_openfda(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/openfda")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "openfda"
        assert body["display_name"] == "openFDA"
        assert body["supports_oauth"] is False
        api_key = body["credentials_schema"]["properties"]["api_key"]
        assert api_key[SECRET_MARKER] is True
        assert body["config_schema"]["properties"]["count_limit_per_field"]["maximum"] == 1000
        assert body["features"]["trigger_modes"] == ["scheduled", "manual"]

    def test_get_single_type_arxiv(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/arxiv")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "arxiv"
        assert body["display_name"] == "arXiv"
        assert body["supports_oauth"] is False
        assert body["credentials_schema"]["properties"] == {}
        assert body["config_schema"]["properties"]["ingest"]["properties"]["documents"]["enum"] == [
            "off",
            "extract",
        ]

    def test_get_single_type_coingecko(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/coingecko")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "coingecko"
        assert body["display_name"] == "CoinGecko"
        days = body["config_schema"]["properties"]["days"]
        assert days["type"] == "string"
        assert days["enum"] == ["1", "7", "14", "30", "90", "180"]
        assert days["default"] == "30"
        assert body["features"]["trigger_modes"] == ["scheduled", "manual"]
        assert body["features"]["minimum_sync_interval_minutes"] == 5

    def test_get_single_type_yahoo_finance_intraday_capabilities(
        self,
        admin_client: TestClient,
    ):
        response = admin_client.get("/api/connectors/types/yahoo_finance")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "yahoo_finance"
        interval = body["config_schema"]["properties"]["interval"]
        assert interval["type"] == "string"
        assert "5m" in interval["enum"]
        assert interval["default"] == "1d"
        assert body["features"]["trigger_modes"] == ["scheduled", "manual"]
        assert body["features"]["minimum_sync_interval_minutes"] == 5

    def test_get_single_type_yahoo_finance_live_market_data_capabilities(
        self,
        admin_client: TestClient,
    ):
        response = admin_client.get("/api/connectors/types/yahoo_finance_live_market_data")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "yahoo_finance_live_market_data"
        assert body["display_name"] == "Yahoo Finance Live Market Data"
        assert body["features"]["supports_streaming"] is True
        assert body["features"]["trigger_modes"] == ["stream", "manual"]
        assert body["config_schema"]["properties"]["symbols"]["type"] == "array"

    def test_get_single_type_icloud_contacts(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/icloud_contacts")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "icloud_contacts"
        assert body["display_name"] == "iCloud Contacts"
        assert body["supports_oauth"] is False
        assert (
            body["credentials_schema"]["properties"]["app_specific_password"]["x-lodge-secret"]
            is True
        )
        assert body["config_schema"]["properties"]["materialize_table"]["default"] is True
        assert body["features"]["protocol"] == "carddav"

    def test_get_single_type_firecrawl(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/firecrawl")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "firecrawl"
        assert body["display_name"] == "Firecrawl"
        assert body["supports_oauth"] is False
        # The bearer-token API key must be marked secret so the admin
        # form generator masks the input.
        api_key = body["credentials_schema"]["properties"]["api_key"]
        assert api_key[SECRET_MARKER] is True
        # Base URL defaults to the configured self-hosted Firecrawl target.
        api_base_url = body["config_schema"]["properties"]["api_base_url"]
        assert api_base_url["default"] == FIRECRAWL_DEFAULT_BASE_URL
        # operation + seed_mode are both required so the operator has
        # to make explicit choices between the five Firecrawl operations
        # and the items source.
        assert body["config_schema"]["required"] == ["operation", "seed_mode"]
        operation = body["config_schema"]["properties"]["operation"]
        assert operation["enum"] == ["scrape", "extract", "search", "map", "crawl"]
        assert operation["default"] == "scrape"
        seed_mode = body["config_schema"]["properties"]["seed_mode"]
        assert seed_mode["enum"] == ["list", "datatable"]
        query_template = body["config_schema"]["properties"]["query_template"]
        assert query_template["format"] == "textarea"
        # Crawl bounds must be exposed so the form generator surfaces
        # the bounded controls the runtime relies on.
        crawl_max_wait = body["config_schema"]["properties"]["crawl_max_wait_seconds"]
        assert crawl_max_wait["minimum"] == 30
        assert crawl_max_wait["maximum"] == 3600

    def test_get_single_type_courtlistener_recap(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/courtlistener_recap")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "courtlistener_recap"
        assert body["display_name"] == "CourtListener RECAP"
        assert body["supports_oauth"] is False
        api_token = body["credentials_schema"]["properties"]["api_token"]
        assert api_token["format"] == "password"
        assert api_token[SECRET_MARKER] is True
        resource = body["config_schema"]["properties"]["resource"]
        assert resource["enum"] == [
            "recap_documents",
            "docket_entries",
            "dockets",
            "parties",
            "attorneys",
        ]
        properties = body["config_schema"]["properties"]
        assert "query_params_json" not in properties
        assert properties["court_id"]["type"] == "string"
        assert properties["docket_id"]["type"] == "integer"
        assert properties["pacer_doc_ids"]["type"] == "array"
        assert properties["date_modified_on_or_after"]["format"] == "date"
        assert properties["advanced_filters"]["type"] == "object"
        assert properties["advanced_filters"]["properties"]["filter_1_name"]["type"] == "string"
        assert body["features"]["trigger_modes"] == ["scheduled", "manual"]

    def test_get_single_type_coinbase_market_data(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/coinbase_market_data")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "coinbase_market_data"
        assert body["display_name"] == "Coinbase Market Data"
        assert body["config_schema"]["properties"]["product_ids"]["type"] == "array"
        features = body["features"]
        assert "stream" in features["trigger_modes"]
        assert features["supports_live_capture"] is True
        assert features["minimum_sync_interval_minutes"] == 5

    def test_get_single_type_hyperliquid_market_data(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/hyperliquid_market_data")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "hyperliquid_market_data"
        assert body["display_name"] == "Hyperliquid Market Data"
        assert body["features"]["trigger_modes"] == ["scheduled", "manual", "stream"]
        assert body["features"]["supports_streaming"] is True
        assert body["supports_oauth"] is False
        assert body["credentials_schema"]["properties"] == {}
        assert body["config_schema"]["properties"]["symbols"]["type"] == "array"
        features = body["features"]
        assert "stream" in features["trigger_modes"]
        assert features["supports_live_capture"] is True
        assert features["minimum_sync_interval_minutes"] == 5

    def test_get_single_type_college_football_data(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/college_football_data")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "college_football_data"
        assert body["display_name"] == "CollegeFootballData.com"
        assert body["supports_oauth"] is False
        assert body["credentials_schema"]["properties"]["api_key"]["x-lodge-secret"] is True
        assert body["config_schema"]["properties"]["streams"]["type"] == "array"
        assert body["features"]["supports_incremental"] is False

    def test_get_single_type_college_basketball_data(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/college_basketball_data")
        assert response.status_code == 200
        body = response.json()
        assert body["connector_type"] == "college_basketball_data"
        assert body["display_name"] == "CollegeBasketballData.com"
        assert body["supports_oauth"] is False
        assert body["credentials_schema"]["properties"]["api_key"]["x-lodge-secret"] is True
        assert body["config_schema"]["properties"]["season"]["type"] == "integer"
        assert body["features"]["minimum_sync_interval_minutes"] == 60

    def test_unknown_type_is_404(self, admin_client: TestClient):
        response = admin_client.get("/api/connectors/types/does_not_exist")
        assert response.status_code == 404

    def test_every_spec_satisfies_renderable_subset(self, admin_client: TestClient):
        """Every registered source's spec must use only the JSON Schema
        subset the form generator can render.

        Adding a new source that violates this fails the test loudly,
        so the author has to either fix the spec or extend the renderer.
        """
        response = admin_client.get("/api/connectors/types")
        assert response.status_code == 200
        body = response.json()
        assert len(body) >= 4
        for entry in body:
            label = entry["connector_type"]
            _validate_top_level_schema(f"{label}.config_schema", entry["config_schema"])
            _validate_top_level_schema(f"{label}.credentials_schema", entry["credentials_schema"])
