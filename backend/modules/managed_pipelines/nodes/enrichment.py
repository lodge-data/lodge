"""Row-enrichment managed-pipeline node definitions."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.managed_pipelines.nodes.constants import (
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
    UPSTREAM_NODE_FIELD_SCHEMA,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

WEB_ENRICH_MAX_RESULTS_PER_ROW = 5

ENRICHMENT_NODE_DEFINITIONS: tuple[PipelineNodeDefinition, ...] = (
    PipelineNodeDefinition(
        key="enrich:geocode",
        node_type=ManagedPipelineNodeType.GEOCODE.value,
        category="operation",
        label="Geocode",
        description=(
            "Add latitude and longitude columns by looking up each "
            "incoming row's address."
        ),
        icon="nominatim",
        color="emerald",
        draft_config_schema={
            "type": "object",
            "properties": {
                "address_field": {
                    "type": "string",
                    "default": "address",
                    "title": "Address column",
                    "description": (
                        "Column of the incoming rows holding the address "
                        "to geocode."
                    ),
                },
                "query_template": {
                    "type": "string",
                    "title": "Location query",
                    "description": (
                        "Optional query built from multiple incoming columns. "
                        "Use {column_name} placeholders, for example "
                        "{site_name} {city}. When set, this takes precedence "
                        "over Address column."
                    ),
                },
                "output_prefix": {
                    "type": "string",
                    "default": "geo_",
                    "title": "New column prefix",
                    "description": (
                        "Prefix for the added latitude, longitude, and "
                        "display name columns."
                    ),
                },
                UPSTREAM_KEY: UPSTREAM_NODE_FIELD_SCHEMA,
            },
        },
        optional_config=frozenset(
            {"address_field", "query_template", "output_prefix", UPSTREAM_KEY}
        ),
        default_config={"address_field": "address", "output_prefix": "geo_"},
        input_ports=(
            PipelineNodePort(
                key="rows",
                label="Rows",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="rows",
                label="Geocoded rows",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="output",
                cardinality="many",
            ),
        ),
        emitted_events=("enrichment.geocode",),
        progress_events=(NODE_PROGRESS_EVENT,),
        runtime_handler="geocode",
    ),
    PipelineNodeDefinition(
        key="enrich:web",
        node_type=ManagedPipelineNodeType.WEB_ENRICH.value,
        category="operation",
        label="Web enrichment",
        description=(
            "Add web search results (title, link, snippet) to each "
            "incoming row."
        ),
        icon="compass",
        color="emerald",
        draft_config_schema={
            "type": "object",
            "properties": {
                "query_template": {
                    "type": "string",
                    "title": "Search query",
                    "description": (
                        "What to look up for each row. Use {column_name} "
                        "placeholders to insert that row's values."
                    ),
                },
                "provider": {
                    "type": "string",
                    "enum": ["ddgs", "searxng", "exa"],
                    "default": "ddgs",
                    "title": "Search provider",
                    "description": (
                        "DDGS needs no key. SearXNG uses the system-configured instance. "
                        "Exa remains available for existing paid setups."
                    ),
                },
                "results_per_row": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": WEB_ENRICH_MAX_RESULTS_PER_ROW,
                    "default": 1,
                    "title": "Results per row",
                    "description": (
                        "How many search results to attach to each row."
                    ),
                },
                "concurrency": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 16,
                    "default": 4,
                    "title": "Concurrent searches",
                    "description": (
                        "Maximum public-web searches in flight at once. "
                        "Keep this bounded to avoid provider throttling."
                    ),
                },
                "output_prefix": {
                    "type": "string",
                    "default": "web_",
                    "title": "New column prefix",
                    "description": (
                        "Prefix for the added title, link, and snippet "
                        "columns."
                    ),
                },
                "static_input_assets": {
                    "type": "array",
                    "items": {"type": "object"},
                    "title": "Input tables",
                    "description": (
                        "Project tables to enrich directly when no upstream "
                        "row-producing step is needed."
                    ),
                },
                UPSTREAM_KEY: UPSTREAM_NODE_FIELD_SCHEMA,
            },
            "required": ["query_template"],
        },
        executable_required_config=frozenset({"query_template"}),
        optional_config=frozenset(
            {
                "provider",
                "results_per_row",
                "concurrency",
                "output_prefix",
                "static_input_assets",
                UPSTREAM_KEY,
            }
        ),
        default_config={
            "provider": "ddgs",
            "results_per_row": 1,
            "concurrency": 4,
            "output_prefix": "web_",
        },
        input_ports=(
            PipelineNodePort(
                key="rows",
                label="Rows",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="rows",
                label="Web-enriched rows",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="output",
                cardinality="many",
            ),
        ),
        emitted_events=("enrichment.web",),
        progress_events=(NODE_PROGRESS_EVENT,),
        runtime_handler="web_enrich",
    ),
)

__all__ = ["ENRICHMENT_NODE_DEFINITIONS", "WEB_ENRICH_MAX_RESULTS_PER_ROW"]
