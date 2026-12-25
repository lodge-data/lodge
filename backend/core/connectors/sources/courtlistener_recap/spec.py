"""ConfigSpec construction for the CourtListener RECAP connector."""

from __future__ import annotations

from backend.core.connectors.sources.courtlistener_recap.config import (
    _DEFAULT_MAX_RECORDS,
    _DEFAULT_PAGE_SIZE,
    _DEFAULT_RETRY_BASE_DELAY_SECONDS,
    _DEFAULT_RETRY_MAX_ATTEMPTS,
    _DEFAULT_RETRY_MAX_DELAY_SECONDS,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_FILTER_KEY_LENGTH,
    _MAX_FILTER_VALUE_LENGTH,
    _MAX_MAX_RECORDS,
    _MAX_PAGE_SIZE,
    _MAX_RETRY_BASE_DELAY_SECONDS,
    _MAX_RETRY_MAX_ATTEMPTS,
    _MAX_RETRY_MAX_DELAY_SECONDS,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_RECORDS,
    _MIN_PAGE_SIZE,
    _MIN_RETRY_BASE_DELAY_SECONDS,
    _MIN_RETRY_MAX_ATTEMPTS,
    _MIN_RETRY_MAX_DELAY_SECONDS,
    _MIN_TIMEOUT_SECONDS,
    _RESOURCE_ENDPOINTS,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def courtlistener_recap_config_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="CourtListener RECAP",
        documentation_url="https://www.courtlistener.com/help/api/rest/pacer/",
        config_schema={
            "type": "object",
            "required": ["resource", "max_records_per_sync"],
            "properties": {
                "resource": {
                    "type": "string",
                    "title": "Resource",
                    "description": (
                        "CourtListener PACER/RECAP resource to pull. Use the filters below "
                        "to constrain this to a docket, court, case, or document set."
                    ),
                    "default": "recap_documents",
                    "enum": list(_RESOURCE_ENDPOINTS),
                },
                "court_id": {
                    "type": "string",
                    "title": "Court ID",
                    "description": "CourtListener court code, for example dcd, ca9, or scotus.",
                    "maxLength": 32,
                },
                "docket_id": {
                    "type": "integer",
                    "title": "Docket ID",
                    "description": "CourtListener docket id to pull from.",
                },
                "docket_number": {
                    "type": "string",
                    "title": "Docket number",
                    "description": "Court docket number, for example 1:24-cv-00001.",
                    "maxLength": 128,
                },
                "case_name": {
                    "type": "string",
                    "title": "Case name contains",
                    "description": "Case-name text to search for on the selected resource.",
                    "maxLength": 512,
                },
                "docket_entry_id": {
                    "type": "integer",
                    "title": "Docket entry ID",
                },
                "recap_document_id": {
                    "type": "integer",
                    "title": "RECAP document ID",
                },
                "pacer_doc_id": {
                    "type": "string",
                    "title": "PACER document ID",
                    "maxLength": 128,
                },
                "pacer_doc_ids": {
                    "type": "array",
                    "title": "PACER document IDs",
                    "description": "Add one or more PACER document IDs.",
                    "items": {"type": "string"},
                },
                "document_number": {
                    "type": "integer",
                    "title": "Document number",
                },
                "attachment_number": {
                    "type": "integer",
                    "title": "Attachment number",
                },
                "date_modified_on_or_after": {
                    "type": "string",
                    "title": "Modified on or after",
                    "format": "date",
                },
                "date_modified_on_or_before": {
                    "type": "string",
                    "title": "Modified on or before",
                    "format": "date",
                },
                "date_filed_on_or_after": {
                    "type": "string",
                    "title": "Filed on or after",
                    "format": "date",
                },
                "date_filed_on_or_before": {
                    "type": "string",
                    "title": "Filed on or before",
                    "format": "date",
                },
                "advanced_filters": {
                    "type": "object",
                    "title": "Advanced CourtListener filters",
                    "description": (
                        "Optional CourtListener API filter names and values for filters "
                        "that are not exposed above."
                    ),
                    "properties": {
                        "filter_1_name": {
                            "type": "string",
                            "title": "Filter 1 name",
                            "description": "For example docket_entry__docket__court.",
                            "maxLength": _MAX_FILTER_KEY_LENGTH,
                        },
                        "filter_1_value": {
                            "type": "string",
                            "title": "Filter 1 value",
                            "maxLength": _MAX_FILTER_VALUE_LENGTH,
                        },
                        "filter_2_name": {
                            "type": "string",
                            "title": "Filter 2 name",
                            "maxLength": _MAX_FILTER_KEY_LENGTH,
                        },
                        "filter_2_value": {
                            "type": "string",
                            "title": "Filter 2 value",
                            "maxLength": _MAX_FILTER_VALUE_LENGTH,
                        },
                        "filter_3_name": {
                            "type": "string",
                            "title": "Filter 3 name",
                            "maxLength": _MAX_FILTER_KEY_LENGTH,
                        },
                        "filter_3_value": {
                            "type": "string",
                            "title": "Filter 3 value",
                            "maxLength": _MAX_FILTER_VALUE_LENGTH,
                        },
                        "filter_4_name": {
                            "type": "string",
                            "title": "Filter 4 name",
                            "maxLength": _MAX_FILTER_KEY_LENGTH,
                        },
                        "filter_4_value": {
                            "type": "string",
                            "title": "Filter 4 value",
                            "maxLength": _MAX_FILTER_VALUE_LENGTH,
                        },
                        "filter_5_name": {
                            "type": "string",
                            "title": "Filter 5 name",
                            "maxLength": _MAX_FILTER_KEY_LENGTH,
                        },
                        "filter_5_value": {
                            "type": "string",
                            "title": "Filter 5 value",
                            "maxLength": _MAX_FILTER_VALUE_LENGTH,
                        },
                    },
                },
                "max_records_per_sync": {
                    "type": "integer",
                    "title": "Maximum records per sync",
                    "default": _DEFAULT_MAX_RECORDS,
                    "minimum": _MIN_MAX_RECORDS,
                    "maximum": _MAX_MAX_RECORDS,
                },
                "page_size": {
                    "type": "integer",
                    "title": "Page size",
                    "default": _DEFAULT_PAGE_SIZE,
                    "minimum": _MIN_PAGE_SIZE,
                    "maximum": _MAX_PAGE_SIZE,
                },
                "include_plain_text": {
                    "type": "boolean",
                    "title": "Include document plain text",
                    "description": (
                        "For recap_documents, use CourtListener's extracted filing text "
                        "when available. Disable only for metadata-only corpora."
                    ),
                    "default": True,
                },
                "require_plain_text": {
                    "type": "boolean",
                    "title": "Only documents with extracted text",
                    "description": (
                        "For recap_documents, skip metadata-only records that do not "
                        "include CourtListener plain_text. Useful for demo corpora and "
                        "text-analysis pipelines."
                    ),
                    "default": False,
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "title": "Request timeout seconds",
                    "default": _DEFAULT_TIMEOUT_SECONDS,
                    "minimum": _MIN_TIMEOUT_SECONDS,
                    "maximum": _MAX_TIMEOUT_SECONDS,
                },
                "request_retry_max_attempts": {
                    "type": "integer",
                    "title": "Retry attempts",
                    "description": (
                        "Maximum attempts for transient CourtListener API failures, "
                        "including read timeouts, network errors, 429s, and short 5xxs."
                    ),
                    "default": _DEFAULT_RETRY_MAX_ATTEMPTS,
                    "minimum": _MIN_RETRY_MAX_ATTEMPTS,
                    "maximum": _MAX_RETRY_MAX_ATTEMPTS,
                },
                "request_retry_base_delay_seconds": {
                    "type": "integer",
                    "title": "Retry starting delay seconds",
                    "description": "Initial exponential-backoff delay between retry attempts.",
                    "default": _DEFAULT_RETRY_BASE_DELAY_SECONDS,
                    "minimum": _MIN_RETRY_BASE_DELAY_SECONDS,
                    "maximum": _MAX_RETRY_BASE_DELAY_SECONDS,
                },
                "request_retry_max_delay_seconds": {
                    "type": "integer",
                    "title": "Retry maximum delay seconds",
                    "description": (
                        "Largest per-attempt backoff delay before the connector lets the "
                        "sync fail and be retried by scheduling."
                    ),
                    "default": _DEFAULT_RETRY_MAX_DELAY_SECONDS,
                    "minimum": _MIN_RETRY_MAX_DELAY_SECONDS,
                    "maximum": _MAX_RETRY_MAX_DELAY_SECONDS,
                },
                "user_agent": {
                    "type": "string",
                    "title": "User-Agent",
                    "default": _DEFAULT_USER_AGENT,
                    "maxLength": 512,
                },
            },
        },
        credentials_schema={
            "type": "object",
            "required": ["api_token"],
            "properties": {
                "api_token": {
                    "type": "string",
                    "title": "CourtListener API token",
                    "description": "Required for CourtListener PACER/RECAP API access.",
                    "format": "password",
                    SECRET_MARKER: True,
                }
            },
        },
        supports_oauth=False,
        features={
            "trigger_modes": ["scheduled", "manual"],
            "minimum_sync_interval_minutes": 5,
            "supports_incremental": True,
        },
    )
