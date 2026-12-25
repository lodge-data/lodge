"""Config spec for the Wikidata source."""

from __future__ import annotations

from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec
from backend.core.connectors.sources.wikidata.config import (
    _DEFAULT_MAX_RESULTS,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_RESULTS,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_RESULTS,
    _MIN_TIMEOUT_SECONDS,
)


def build_wikidata_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Wikidata (SPARQL)",
        documentation_url="https://www.wikidata.org/wiki/Wikidata:SPARQL_query_service",
        config_schema={
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {
                    "type": "string",
                    "title": "SPARQL SELECT query",
                    "description": (
                        "SELECT query against the Wikidata Query Service. "
                        "CONSTRUCT/DESCRIBE/ASK and INSERT/DELETE are rejected. "
                        "Include a LIMIT clause for politeness."
                    ),
                },
                "editable_items": {
                    "type": "array",
                    "title": "Editable item IDs",
                    "items": {"type": "string", "pattern": "^Q[1-9][0-9]{0,9}$"},
                },
                "primary_key_var": {
                    "type": "string",
                    "title": "Primary-key variable",
                    "description": (
                        "Optional. The SPARQL variable to upsert rows by "
                        "(e.g. 'item' for ?item). Inferred from common names "
                        "when blank."
                    ),
                },
                "output_table_name": {
                    "type": "string",
                    "default": _DEFAULT_OUTPUT_TABLE_NAME,
                    "title": "Output DataTable name",
                },
                "user_agent": {
                    "type": "string",
                    "default": _DEFAULT_USER_AGENT,
                    "title": "HTTP User-Agent",
                    "description": (
                        "WDQS blocks default UAs. Override with one that "
                        "identifies your application + contact for high-volume use."
                    ),
                },
                "max_results": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_RESULTS,
                    "minimum": _MIN_MAX_RESULTS,
                    "maximum": _MAX_MAX_RESULTS,
                    "title": "Max result rows per sync",
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_TIMEOUT_SECONDS,
                    "minimum": _MIN_TIMEOUT_SECONDS,
                    "maximum": _MAX_TIMEOUT_SECONDS,
                    "title": "Request timeout (seconds)",
                    "description": (
                        "WDQS enforces a 60s execution limit; pick a client "
                        "timeout >= that for queries that may approach it."
                    ),
                },
            },
        },
        credentials_schema={
            "type": "object",
            "properties": {
                "publishing_token": {
                    "type": "string",
                    "title": "Wikimedia edit access token (writes only)",
                    SECRET_MARKER: True,
                }
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 60,
            "minimum_sync_interval_minutes": 15,
            "rate_limit_notes": (
                "WDQS limits a single client to ~60 requests per minute and "
                "60s per query. Keep sync interval >= 15 min to stay polite; "
                "complex queries should run at hourly cadence or longer."
            ),
        },
        handler_categories=[],
    )
