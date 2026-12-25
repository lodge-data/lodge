"""Config spec for the SEC EDGAR source."""

from __future__ import annotations

from backend.core.connectors.sources.sec_edgar.config import (
    _DEFAULT_MAX_FILINGS_PER_CIK,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_FILINGS_PER_CIK,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_FILINGS_PER_CIK,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import ConfigSpec


def build_sec_edgar_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="SEC EDGAR",
        documentation_url="https://www.sec.gov/edgar/sec-api-documentation",
        config_schema={
            "type": "object",
            "required": ["ciks"],
            "properties": {
                "ciks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "CIK identifiers",
                    "description": (
                        "SEC CIK identifiers (e.g. '320193' for "
                        "Apple). Any of the accepted forms work; "
                        "stored as 10-digit zero-padded. Max 50."
                    ),
                },
                "filing_types": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Filing type allowlist",
                    "description": (
                        "Only emit filings whose form matches one of "
                        "these (e.g. '10-K', '10-Q', '8-K', '4'). Leave "
                        "empty to emit all filing types."
                    ),
                },
                "max_filings_per_cik_per_sync": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_FILINGS_PER_CIK,
                    "minimum": _MIN_MAX_FILINGS_PER_CIK,
                    "maximum": _MAX_MAX_FILINGS_PER_CIK,
                    "title": "Max filings per CIK per sync",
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
                        "SEC fair-access policy requires a UA with "
                        "contact info. Override with your own email "
                        "or URL for high-volume use."
                    ),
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
            "supports_incremental": True,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 360,
            "minimum_sync_interval_minutes": 15,
            "rate_limit_notes": (
                "SEC EDGAR limits each IP to 10 requests per second. "
                "Each sync issues 1 request per configured CIK; "
                "default config (50 CIKs) is ~5s of sequential "
                "requests, well under the limit."
            ),
        },
        handler_categories=[],
    )
