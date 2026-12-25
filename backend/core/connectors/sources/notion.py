"""Notion connector implemented against Notion's native REST API."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar, Optional

from backend.core.connectors.sources.http_json import HttpJsonSource, HttpJsonStreamSpec
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER

_NOTION_BASE = "https://api.notion.com/v1"
_NOTION_VERSION = "2022-06-28"


def _search_body(object_type: str) -> Callable[[Optional[str]], dict[str, Any]]:
    def _build(cursor: Optional[str]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "filter": {"value": object_type, "property": "object"},
            "sort": {"timestamp": "last_edited_time", "direction": "descending"},
        }
        if cursor:
            body["start_cursor"] = cursor
        return body

    return _build


@SourceRegistry.register
class NotionSource(HttpJsonSource):
    connector_type = "notion"
    _DISPLAY_NAME = "Notion"
    _DOCUMENTATION_URL = "https://developers.notion.com/docs/authorization"
    _OAUTH_PROVIDER_KEY = "notion"
    _CHECK_STREAM = "users"
    _CONFIG_SCHEMA: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "start_date": {
                "type": "string",
                "title": "Start date",
                "description": "Earliest record date to ingest, in RFC 3339 format.",
                "default": "2020-01-01T00:00:00.000Z",
            }
        },
    }
    _CREDENTIALS_SCHEMA: ClassVar[dict] = {
        "type": "object",
        "title": "Authentication",
        "required": ["access_token"],
        "properties": {
            "access_token": {
                "type": "string",
                "title": "Notion access token",
                "description": "OAuth2 or internal-integration bearer token.",
                SECRET_MARKER: True,
            }
        },
    }
    _STREAMS = (
        HttpJsonStreamSpec(
            name="users",
            method="GET",
            url=f"{_NOTION_BASE}/users",
            record_path=("results",),
            primary_key="id",
            page_size_param="page_size",
            page_size=100,
            cursor_param="start_cursor",
            next_cursor_field="next_cursor",
            has_more_field="has_more",
        ),
        HttpJsonStreamSpec(
            name="pages",
            method="POST",
            url=f"{_NOTION_BASE}/search",
            record_path=("results",),
            primary_key="id",
            cursor_field="last_edited_time",
            body_factory=_search_body("page"),
            page_size_param="page_size",
            page_size=100,
            cursor_param="start_cursor",
            cursor_location="body_json",
            next_cursor_field="next_cursor",
            has_more_field="has_more",
            minimum_cursor_config_field="start_date",
            stop_when_cursor_reached=True,
        ),
        HttpJsonStreamSpec(
            name="databases",
            method="POST",
            url=f"{_NOTION_BASE}/search",
            record_path=("results",),
            primary_key="id",
            cursor_field="last_edited_time",
            body_factory=_search_body("database"),
            page_size_param="page_size",
            page_size=100,
            cursor_param="start_cursor",
            cursor_location="body_json",
            next_cursor_field="next_cursor",
            has_more_field="has_more",
            minimum_cursor_config_field="start_date",
            stop_when_cursor_reached=True,
        ),
    )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.credentials.get('access_token', '')}",
            "Notion-Version": _NOTION_VERSION,
        }


__all__ = ["NotionSource"]
