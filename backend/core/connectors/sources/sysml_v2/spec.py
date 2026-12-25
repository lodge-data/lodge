"""Connector spec (config and credential JSON schema) for ``sysml_v2``."""

from __future__ import annotations

from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec
from backend.core.connectors.sources.sysml_v2.config import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE


def build_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="SysML v2 Model",
        documentation_url="https://www.omg.org/spec/SysML/2.0/",
        config_schema={
            "type": "object",
            "properties": {
                "base_url": {
                    "type": "string",
                    "format": "uri",
                    "title": "API server URL",
                    "description": (
                        "Base URL of a SysML v2 Systems Modeling API server, for example "
                        "https://sysml.example.org/api (the part before /projects). "
                        "Leave empty when reading an uploaded file."
                    ),
                },
                "project_id": {
                    "type": "string",
                    "title": "Project id",
                    "description": "Project id on the server; required with the API server URL.",
                },
                "commit_id": {
                    "type": "string",
                    "title": "Commit id",
                    "description": (
                        "A specific commit to read. Leave empty to read the head of the "
                        "project's default branch."
                    ),
                },
                "branch_id": {
                    "type": "string",
                    "title": "Branch id",
                    "description": "Read the head of this branch instead of the default branch.",
                },
                "file_asset_id": {
                    "type": "string",
                    "title": "Uploaded file id",
                    "description": (
                        "Id of a SysML v2 JSON export uploaded to this project, as exported by "
                        "the API or the pilot implementation. Use instead of the API server."
                    ),
                },
                "page_size": {
                    "type": "integer",
                    "title": "Elements per request",
                    "minimum": 1,
                    "maximum": MAX_PAGE_SIZE,
                    "default": DEFAULT_PAGE_SIZE,
                },
            },
        },
        credentials_schema={
            "type": "object",
            "properties": {
                "bearer_token": {
                    "type": "string",
                    "format": "password",
                    "title": "Bearer token",
                    "description": "Optional. Sent as a bearer token to the API server only.",
                    SECRET_MARKER: True,
                },
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 1440,
        },
    )


__all__ = ["build_spec"]
