"""Minimal native HTTP connector template.

Copy this file to ``backend/core/connectors/sources/<name>.py`` when adding a
small JSON API connector. In the copied file, rename the class and
``connector_type``, add ``@SourceRegistry.register`` above the class, and add an
eager import in ``backend/core/connectors/sources/__init__.py``.

This template is executable and covered by unit tests, but it is not registered
with the production ``SourceRegistry``. Keeping it out of the eager imports
prevents a fictional connector from appearing in the admin UI.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, ClassVar, Optional

from backend.core.connectors.sources.base import Stream
from backend.core.connectors.sources.http_json import (
    HttpJsonSource,
    HttpJsonStream,
    HttpJsonStreamSpec,
)
from backend.core.connectors.sources.spec import SECRET_MARKER

TEMPLATE_INCIDENTS_URL = "https://api.example.invalid/v1/incidents"
_USER_AGENT = "LodgeMinimalConnectorTemplate/1.0"


class MinimalHttpConnectorConfigError(ValueError):
    """Raised when the template connector receives invalid operator input."""


def _required_string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise MinimalHttpConnectorConfigError(f"{key} must be a non-empty string")
    return value.strip()


def _optional_string(data: dict[str, Any], key: str) -> Optional[str]:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise MinimalHttpConnectorConfigError(f"{key} must be a non-empty string when set")
    return value.strip()


def _positive_int(data: dict[str, Any], key: str, *, default: int, maximum: int) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise MinimalHttpConnectorConfigError(f"{key} must be an integer")
    if value < 1 or value > maximum:
        raise MinimalHttpConnectorConfigError(f"{key} must be between 1 and {maximum}")
    return value


class MinimalHttpConnectorSource(HttpJsonSource):
    """Copyable source for a small JSON API with cursor pagination.

    The example API returns pages shaped like::

        {
          "data": [
            {"id": "inc-1", "title": "Login issue", "updated_at": "2026-05-01T00:00:00Z"}
          ],
          "has_more": true,
          "next_cursor": "opaque-page-token"
        }

    Each incident becomes a document record through the internal-state
    ``record_ingester`` path. For table-first APIs, use this same read path but
    set ``emit_documents = False`` on the stream and write DataTables from
    ``finalize_sync`` after the stream drains.
    """

    connector_type: ClassVar[str] = "minimal_http_template"
    OUTPUT_KINDS = ("documents",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["workspace_id"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    _DISPLAY_NAME = "Minimal HTTP Template"
    _DOCUMENTATION_URL = "https://docs.lodgelabs.ai/getting-started/connect-your-data"
    _CONFIG_SCHEMA = {
        "type": "object",
        "required": ["workspace_id"],
        "properties": {
            "workspace_id": {
                "type": "string",
                "title": "Workspace ID",
                "minLength": 1,
                "description": "Stable upstream workspace or project identifier to sync.",
            },
            "since": {
                "type": "string",
                "format": "date",
                "title": "First sync start date",
                "description": "Optional YYYY-MM-DD lower bound used before a cursor exists.",
            },
            "max_records": {
                "type": "integer",
                "title": "Maximum records per sync",
                "default": 1000,
                "minimum": 1,
                "maximum": 10000,
            },
        },
    }
    _CREDENTIALS_SCHEMA = {
        "type": "object",
        "required": ["api_key"],
        "properties": {
            "api_key": {
                "type": "string",
                "format": "password",
                SECRET_MARKER: True,
                "description": "Bearer token issued by the upstream service.",
            },
        },
    }
    _STREAMS = (
        HttpJsonStreamSpec(
            name="incidents",
            method="GET",
            url=TEMPLATE_INCIDENTS_URL,
            record_path=("data",),
            primary_key="id",
            cursor_field="updated_at",
            base_params={"limit": 100},
            cursor_param="cursor",
            next_cursor_field="next_cursor",
            has_more_field="has_more",
            minimum_cursor_config_field="since",
            stop_when_cursor_reached=True,
        ),
    )
    _CHECK_STREAM = "incidents"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials=credentials, config=config)
        self._api_key = _required_string(credentials, "api_key")
        self._workspace_id = _required_string(config, "workspace_id")
        self._since = _optional_string(config, "since")
        self._max_records = _positive_int(
            config,
            "max_records",
            default=1000,
            maximum=10000,
        )

    def streams(self) -> list[Stream]:
        return [
            HttpJsonStream(
                source=self,
                spec=replace(self._STREAMS[0], max_records=self._max_records),
            )
        ]

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._api_key}",
            "User-Agent": _USER_AGENT,
        }

    def _fetch_page(
        self,
        stream_spec: HttpJsonStreamSpec,
        *,
        cursor: Optional[str],
    ) -> dict[str, Any]:
        params = dict(stream_spec.base_params)
        params["workspace_id"] = self._workspace_id
        if self._since:
            params["since"] = self._since
        return super()._fetch_page(
            replace(stream_spec, base_params=params),
            cursor=cursor,
        )


__all__ = [
    "MinimalHttpConnectorConfigError",
    "MinimalHttpConnectorSource",
    "TEMPLATE_INCIDENTS_URL",
]
