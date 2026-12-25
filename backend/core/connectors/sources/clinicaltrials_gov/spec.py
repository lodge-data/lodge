"""ConfigSpec construction for the ClinicalTrials.gov connector."""

from __future__ import annotations

from backend.core.connectors.sources.clinicaltrials_gov.config import (
    _DEFAULT_MAX_STUDIES,
    _DEFAULT_OUTPUT_PREFIX,
    _DEFAULT_PAGE_SIZE,
    _DEFAULT_QUERY_TERM,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_STUDIES,
    _MAX_OUTPUT_PREFIX_LENGTH,
    _MAX_PAGE_SIZE,
    _MAX_QUERY_LENGTH,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_STUDIES,
    _MIN_PAGE_SIZE,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import ConfigSpec


def clinicaltrials_gov_config_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="ClinicalTrials.gov",
        documentation_url="https://clinicaltrials.gov/data-api/api",
        config_schema={
            "type": "object",
            "required": ["query_term"],
            "properties": {
                "query_term": {
                    "type": "string",
                    "format": "textarea",
                    "title": "Search query",
                    "description": (
                        "ClinicalTrials.gov query.term expression. Complex "
                        "queries may use the site's documented search syntax."
                    ),
                    "default": _DEFAULT_QUERY_TERM,
                    "minLength": 1,
                    "maxLength": _MAX_QUERY_LENGTH,
                },
                "max_studies": {
                    "type": "integer",
                    "title": "Maximum studies",
                    "description": "Bounded number of studies to fetch for one sync run.",
                    "default": _DEFAULT_MAX_STUDIES,
                    "minimum": _MIN_MAX_STUDIES,
                    "maximum": _MAX_MAX_STUDIES,
                },
                "page_size": {
                    "type": "integer",
                    "title": "Page size",
                    "description": "ClinicalTrials.gov API page size, capped at 1000.",
                    "default": _DEFAULT_PAGE_SIZE,
                    "minimum": _MIN_PAGE_SIZE,
                    "maximum": _MAX_PAGE_SIZE,
                },
                "output_prefix": {
                    "type": "string",
                    "title": "Output table prefix",
                    "default": _DEFAULT_OUTPUT_PREFIX,
                    "maxLength": _MAX_OUTPUT_PREFIX_LENGTH,
                },
                "user_agent": {
                    "type": "string",
                    "default": _DEFAULT_USER_AGENT,
                    "title": "HTTP User-Agent",
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_TIMEOUT_SECONDS,
                    "minimum": _MIN_TIMEOUT_SECONDS,
                    "maximum": _MAX_TIMEOUT_SECONDS,
                    "title": "Per-request timeout (seconds)",
                },
            },
        },
        credentials_schema={"type": "object", "properties": {}},
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 1440,
            "minimum_sync_interval_minutes": 1440,
            "rate_limit_notes": (
                "ClinicalTrials.gov v2 API is public and unauthenticated. "
                "Keep syncs bounded with max_studies and page_size."
            ),
        },
        handler_categories=[],
    )
