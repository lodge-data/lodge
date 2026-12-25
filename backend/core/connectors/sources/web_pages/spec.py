"""Admin configuration schema for Web Pages."""

from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def build_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Web Pages",
        documentation_url="https://docs.lodgelabs.ai/getting-started/connect-your-data",
        config_schema={
            "type": "object",
            "required": ["seed_mode"],
            "properties": {
                "seed_mode": {
                    "type": "string",
                    "title": "URL source",
                    "enum": ["list", "datatable"],
                    "default": "list",
                },
                "seed_urls": {
                    "type": "array",
                    "title": "Page URLs",
                    "items": {"type": "string"},
                },
                "seed_datatable_id": {
                    "type": "string",
                    "title": "Source DataTable ID",
                },
                "seed_column": {
                    "type": "string",
                    "title": "URL column",
                    "default": "url",
                },
                "retrieval_strategy": {
                    "type": "string",
                    "title": "Retrieval",
                    "enum": ["automatic", "http_only", "firecrawl_only"],
                    "default": "automatic",
                    "description": (
                        "Automatic uses fast HTTP first and Firecrawl only for blocked or "
                        "JavaScript-rendered pages."
                    ),
                },
                "output_table_name": {
                    "type": "string",
                    "title": "Output DataTable name",
                    "default": "web_pages",
                },
                "max_concurrency": {
                    "type": "integer",
                    "title": "Parallel pages",
                    "minimum": 1,
                    "maximum": 64,
                    "default": 16,
                },
                "max_concurrency_per_host": {
                    "type": "integer",
                    "title": "Parallel pages per host",
                    "minimum": 1,
                    "maximum": 16,
                    "default": 4,
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "minimum": 5,
                    "maximum": 180,
                    "default": 30,
                },
                "max_page_bytes": {
                    "type": "integer",
                    "minimum": 1024,
                    "maximum": 25000000,
                    "default": 5000000,
                },
                "firecrawl_api_base_url": {
                    "type": "string",
                    "format": "uri",
                    "title": "Firecrawl URL",
                    "description": "Advanced fallback provider override.",
                },
            },
        },
        credentials_schema={
            "type": "object",
            "properties": {
                "firecrawl_api_key": {
                    "type": "string",
                    "format": "password",
                    SECRET_MARKER: True,
                    "title": "Firecrawl API key",
                }
            },
        },
        supports_oauth=False,
    )
