"""ConfigSpec builder for the Firecrawl connector."""

from __future__ import annotations

from backend.core.connectors.sources.firecrawl.config import (
    _DEFAULT_BASE_URL,
    _DEFAULT_CRAWL_LIMIT,
    _DEFAULT_CRAWL_MAX_DEPTH,
    _DEFAULT_CRAWL_MAX_WAIT_SECONDS,
    _DEFAULT_CRAWL_POLL_INTERVAL_SECONDS,
    _DEFAULT_FORMATS,
    _DEFAULT_MAP_LIMIT,
    _DEFAULT_SCRAPE_CONCURRENCY,
    _DEFAULT_SEARCH_COUNTRY,
    _DEFAULT_SEARCH_LANG,
    _DEFAULT_SEARCH_LIMIT,
    _DEFAULT_TIMEOUT_SECONDS,
    _MAX_CRAWL_LIMIT,
    _MAX_CRAWL_MAX_DEPTH,
    _MAX_CRAWL_MAX_WAIT_SECONDS,
    _MAX_CRAWL_POLL_INTERVAL_SECONDS,
    _MAX_MAP_LIMIT,
    _MAX_SCRAPE_CONCURRENCY,
    _MAX_SEARCH_LIMIT,
    _MAX_TIMEOUT_SECONDS,
    _MIN_CRAWL_LIMIT,
    _MIN_CRAWL_MAX_DEPTH,
    _MIN_CRAWL_MAX_WAIT_SECONDS,
    _MIN_CRAWL_POLL_INTERVAL_SECONDS,
    _MIN_MAP_LIMIT,
    _MIN_SCRAPE_CONCURRENCY,
    _MIN_SEARCH_LIMIT,
    _MIN_TIMEOUT_SECONDS,
    _SUPPORTED_FORMATS,
    _SUPPORTED_OPERATIONS,
    OPERATION_SCRAPE,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def build_firecrawl_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Firecrawl",
        documentation_url="https://docs.firecrawl.dev/api-reference/introduction",
        config_schema={
            "type": "object",
            "required": ["operation", "seed_mode"],
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": list(_SUPPORTED_OPERATIONS),
                    "default": OPERATION_SCRAPE,
                    "title": "Operation",
                    "description": (
                        "Which Firecrawl endpoint to call. 'scrape' "
                        "fetches one URL at a time; 'search' issues "
                        "web search queries; 'map' returns the link "
                        "graph of a site; 'crawl' walks a site and "
                        "scrapes every reachable page (async); 'extract' "
                        "validates schema-defined records and materializes "
                        "one DataTable row per record."
                    ),
                },
                "seed_mode": {
                    "type": "string",
                    "enum": ["list", "datatable"],
                    "default": "list",
                    "title": "Items source",
                    "description": (
                        "Where the items list comes from each sync. "
                        "'list' uses the static items below; "
                        "'datatable' reads a column from an existing "
                        "Lodge DataTable in this project."
                    ),
                },
                "seed_items": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Items",
                    "description": (
                        "Required when seed_mode='list'. URLs for "
                        "scrape/extract/map/crawl (must start with http:// "
                        "or https://). Free-form query strings for "
                        "search."
                    ),
                },
                "seed_datatable_id": {
                    "type": "string",
                    "title": "Seed DataTable ID",
                    "description": (
                        "Required when seed_mode='datatable'. UUID "
                        "of an existing Lodge DataTable in the same "
                        "project."
                    ),
                },
                "query_template": {
                    "type": "string",
                    "format": "textarea",
                    "title": "Search query template",
                    "description": (
                        "Used for operation='search' with seed_mode='datatable'. "
                        "Build one query per DataTable row with simple column "
                        "placeholders, for example: {full_name} {company} "
                        "{city} LinkedIn."
                    ),
                },
                "seed_column": {
                    "type": "string",
                    "title": "Seed column (URL or complete query)",
                    "description": (
                        "Required when seed_mode='datatable' unless search "
                        "query_template is set. For scrape/map/crawl this is "
                        "the URL column. Extract also uses a URL column. "
                        "For search, use this only when one "
                        "column already contains the full query."
                    ),
                },
                "api_base_url": {
                    "type": "string",
                    "format": "uri",
                    "default": _DEFAULT_BASE_URL,
                    "title": "Firecrawl base URL",
                    "description": (
                        "Lodge defaults to a self-hosted Firecrawl on "
                        "the Docker host. Use https://api.firecrawl.dev "
                        "only when targeting Firecrawl Cloud."
                    ),
                },
                "output_table_name": {
                    "type": "string",
                    "title": "Output DataTable name",
                    "description": (
                        "Display name for the DataTable this "
                        "connector materializes. Default depends on "
                        "the operation."
                    ),
                },
                "formats": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": list(_SUPPORTED_FORMATS),
                    },
                    "default": list(_DEFAULT_FORMATS),
                    "title": "Output formats (scrape, or scrape-search-results, or crawl)",
                },
                "max_concurrency": {
                    "type": "integer",
                    "default": _DEFAULT_SCRAPE_CONCURRENCY,
                    "minimum": _MIN_SCRAPE_CONCURRENCY,
                    "maximum": _MAX_SCRAPE_CONCURRENCY,
                    "title": "Concurrent scrape requests",
                    "description": (
                        "Maximum URLs fetched concurrently when operation='scrape'. "
                        "One DataTable-backed connector can process the full URL set; "
                        "raise this only when the Firecrawl deployment has capacity. "
                        "Search, map, crawl, and extract remain serial."
                    ),
                },
                "extraction_schema": {
                    "type": "string",
                    "format": "textarea",
                    "title": "Extraction table contract (JSON Schema)",
                    "description": (
                        "Required for operation='extract'. Provide an object schema "
                        "with a records array whose item properties define scalar "
                        "DataTable columns. Firecrawl extracts JSON and Lodge "
                        "validates every record before materialization."
                    ),
                },
                "extraction_records_field": {
                    "type": "string",
                    "default": "records",
                    "title": "Records array field",
                    "description": ("Top-level schema property containing extracted table rows."),
                },
                "extraction_prompt": {
                    "type": "string",
                    "format": "textarea",
                    "title": "Extraction instructions",
                    "description": (
                        "Optional guidance for Firecrawl's structured extractor. "
                        "The JSON Schema remains the enforced output contract."
                    ),
                },
                "extraction_key_columns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Upsert key columns",
                    "description": (
                        "Optional extracted or Lodge provenance columns used to "
                        "upsert rows. Defaults to source URL plus record index."
                    ),
                },
                "self_hosted_native_extraction_enabled": {
                    "type": "boolean",
                    "default": False,
                    "title": "Self-hosted extraction provider configured",
                    "description": (
                        "Enable only when this self-hosted Firecrawl deployment has "
                        "an AI provider configured for JSON extraction. Leave off to "
                        "route schema extraction through a Codex agent task."
                    ),
                },
                "only_main_content": {
                    "type": "boolean",
                    "default": True,
                    "title": ("Only main content (scrape, extract, scrape-search-results, crawl)"),
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_TIMEOUT_SECONDS,
                    "minimum": _MIN_TIMEOUT_SECONDS,
                    "maximum": _MAX_TIMEOUT_SECONDS,
                    "title": "Per-request timeout (seconds)",
                },
                "search_limit": {
                    "type": "integer",
                    "default": _DEFAULT_SEARCH_LIMIT,
                    "minimum": _MIN_SEARCH_LIMIT,
                    "maximum": _MAX_SEARCH_LIMIT,
                    "title": "Search results per query",
                },
                "search_lang": {
                    "type": "string",
                    "default": _DEFAULT_SEARCH_LANG,
                    "title": "Search language",
                },
                "search_country": {
                    "type": "string",
                    "default": _DEFAULT_SEARCH_COUNTRY,
                    "title": "Search country",
                },
                "scrape_search_results": {
                    "type": "boolean",
                    "default": False,
                    "title": "Scrape each search result",
                    "description": (
                        "When on, also fetches the markdown for "
                        "every search result using the configured "
                        "formats / only-main-content settings."
                    ),
                },
                "map_limit": {
                    "type": "integer",
                    "default": _DEFAULT_MAP_LIMIT,
                    "minimum": _MIN_MAP_LIMIT,
                    "maximum": _MAX_MAP_LIMIT,
                    "title": "Map links per source URL",
                },
                "map_include_subdomains": {
                    "type": "boolean",
                    "default": False,
                    "title": "Include subdomains (map)",
                },
                "map_search": {
                    "type": "string",
                    "title": "Map substring filter",
                    "description": (
                        "Optional server-side substring filter; "
                        "Firecrawl returns only matching links."
                    ),
                },
                "crawl_limit": {
                    "type": "integer",
                    "default": _DEFAULT_CRAWL_LIMIT,
                    "minimum": _MIN_CRAWL_LIMIT,
                    "maximum": _MAX_CRAWL_LIMIT,
                    "title": "Max pages per crawl",
                },
                "crawl_max_depth": {
                    "type": "integer",
                    "default": _DEFAULT_CRAWL_MAX_DEPTH,
                    "minimum": _MIN_CRAWL_MAX_DEPTH,
                    "maximum": _MAX_CRAWL_MAX_DEPTH,
                    "title": "Max crawl depth",
                },
                "crawl_max_wait_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_CRAWL_MAX_WAIT_SECONDS,
                    "minimum": _MIN_CRAWL_MAX_WAIT_SECONDS,
                    "maximum": _MAX_CRAWL_MAX_WAIT_SECONDS,
                    "title": "Max crawl wait (seconds)",
                    "description": (
                        "Cap on per-crawl polling. Completed pages "
                        "still materialize when the cap is hit; the "
                        "row count then includes a status='partial' "
                        "row referencing the crawl id."
                    ),
                },
                "crawl_poll_interval_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_CRAWL_POLL_INTERVAL_SECONDS,
                    "minimum": _MIN_CRAWL_POLL_INTERVAL_SECONDS,
                    "maximum": _MAX_CRAWL_POLL_INTERVAL_SECONDS,
                    "title": "Crawl poll interval (seconds)",
                },
                "crawl_allow_external_links": {
                    "type": "boolean",
                    "default": False,
                    "title": "Allow external links (crawl)",
                },
            },
        },
        credentials_schema={
            "type": "object",
            "required": [],
            "properties": {
                "api_key": {
                    "type": "string",
                    "format": "password",
                    SECRET_MARKER: True,
                    "title": "Firecrawl API key",
                    "description": (
                        "Required only for Firecrawl Cloud. Leave blank "
                        "for the default self-hosted Firecrawl unless "
                        "that instance enforces bearer auth."
                    ),
                },
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 60,
            "minimum_sync_interval_minutes": 5,
            "structured_extraction": {
                "native_requires": (
                    "Firecrawl Cloud credentials or explicit confirmation that "
                    "self-hosted Firecrawl has an extraction AI provider"
                ),
                "agent_fallback_tool": "firecrawl_extract",
            },
            "rate_limit_notes": (
                "Every sync re-runs the configured operation against "
                "every item. SaaS credits accrue per-page; self-"
                "hosted has no credit cap but still pays the per-"
                "page browser cost. Crawl operations are bounded by "
                "crawl_max_wait_seconds + crawl_limit."
            ),
        },
        handler_categories=[],
    )
