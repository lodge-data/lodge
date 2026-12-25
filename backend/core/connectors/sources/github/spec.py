"""Config spec for the GitHub source."""

from __future__ import annotations

from backend.core.connectors.sources.github.config import (
    _DEFAULT_MAX_ISSUES_PER_REPO,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_ISSUES_PER_REPO,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ISSUES_PER_REPO,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def build_github_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        supports_oauth=True,
        oauth_provider_key="github",
        display_name="GitHub Issues + PRs",
        documentation_url="https://docs.github.com/en/rest/issues/issues",
        config_schema={
            "type": "object",
            "required": ["repos"],
            "properties": {
                "repos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Repositories",
                    "description": (
                        "List of 'owner/repo' slugs to track (e.g. 'facebook/react'). Max 20."
                    ),
                },
                "include_closed": {
                    "type": "boolean",
                    "default": True,
                    "title": "Include closed issues/PRs",
                    "description": (
                        "When false, syncs only currently-open "
                        "issues/PRs. Reopens are picked up via the updated_at cursor."
                    ),
                },
                "max_issues_per_repo_per_sync": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_ISSUES_PER_REPO,
                    "minimum": _MIN_MAX_ISSUES_PER_REPO,
                    "maximum": _MAX_MAX_ISSUES_PER_REPO,
                    "title": "Max issues per repo per sync",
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
        credentials_schema={
            "type": "object",
            "required": ["personal_access_token"],
            "properties": {
                "personal_access_token": {
                    "type": "string",
                    "format": "password",
                    SECRET_MARKER: True,
                    "title": "Personal Access Token",
                    "description": (
                        "Create at https://github.com/settings/tokens "
                        "with 'public_repo' scope (or 'repo' for private repositories)."
                    ),
                },
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": True,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 60,
            "minimum_sync_interval_minutes": 15,
            "rate_limit_notes": (
                "GitHub authenticated tier is 5000 req/hour shared "
                "across all connectors using the same token. Each "
                "sync issues ceil(max_issues/100) requests per repo; "
                "default config (20 repos x 500 issues) is 100 req."
            ),
        },
        handler_categories=[],
    )
