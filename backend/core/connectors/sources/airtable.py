"""Airtable connector implemented against Airtable's native HTTP API."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, ClassVar

from backend.core.connectors.sources.base import Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.http_json import (
    HttpJsonSource,
    HttpJsonStream,
    HttpJsonStreamSpec,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import SECRET_MARKER

_BASES_URL = "https://api.airtable.com/v0/meta/bases"
_DEFAULT_MAX_BASES = 100
_MAX_BASE_LIMIT = 1000


class AirtableBasesStream(HttpJsonStream):
    """List Airtable bases, applying Lodge-side base filters."""

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: dict[str, Any] | None = None,
    ) -> AsyncIterator[StreamRecord]:
        emitted = 0
        source = self._source
        async for record in super().read_records(sync_mode, stream_state):
            if isinstance(source, AirtableSource):
                base_id = str(record.data.get("id") or "")
                if source._base_ids and base_id not in source._base_ids:
                    continue
                if emitted >= source._max_bases:
                    return
            yield record
            emitted += 1


@SourceRegistry.register
class AirtableSource(HttpJsonSource):
    connector_type = "airtable"
    _DISPLAY_NAME = "Airtable"
    _OAUTH_PROVIDER_KEY = "airtable"
    _DOCUMENTATION_URL = "https://airtable.com/developers/web/api/introduction"
    _CHECK_STREAM = "bases"
    _CONFIG_SCHEMA: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "base_ids": {
                "type": "array",
                "title": "Base IDs",
                "description": (
                    "Optional Airtable base IDs to sync, such as appXXXXXXXXXXXXXX. "
                    "Leave empty to list every base visible to the token."
                ),
                "items": {"type": "string"},
            },
            "max_bases": {
                "type": "integer",
                "title": "Base limit",
                "description": "Maximum Airtable bases to ingest per sync.",
                "default": _DEFAULT_MAX_BASES,
                "minimum": 1,
                "maximum": _MAX_BASE_LIMIT,
            },
        },
    }
    _CREDENTIALS_SCHEMA: ClassVar[dict] = {
        "type": "object",
        "title": "Authentication",
        "required": ["api_key"],
        "properties": {
            "api_key": {
                "type": "string",
                "title": "Personal Access Token",
                "description": "Airtable Personal Access Token with schema.bases:read scope.",
                SECRET_MARKER: True,
            }
        },
    }
    _STREAMS = (
        HttpJsonStreamSpec(
            name="bases",
            method="GET",
            url=_BASES_URL,
            record_path=("bases",),
            primary_key="id",
            cursor_param="offset",
            next_cursor_field="offset",
        ),
    )

    def __init__(self, credentials: dict, config: dict) -> None:
        super().__init__(credentials, config)
        self._base_ids = _parse_base_ids(config.get("base_ids"))
        self._max_bases = _parse_max_bases(config.get("max_bases", _DEFAULT_MAX_BASES))

    def bind_runtime(self, *, session_factory, connector) -> None:
        from backend.core.connectors.oauth.account_tokens import credential_reader

        self._credential_reader = credential_reader(
            session_factory, connector, self.credentials, self.config
        )

    def streams(self) -> list[Stream]:
        return [AirtableBasesStream(source=self, spec=stream_spec) for stream_spec in self._STREAMS]

    def _headers(self) -> dict[str, str]:
        credentials = (
            self._credential_reader() if hasattr(self, "_credential_reader") else self.credentials
        )
        return {"Authorization": f"Bearer {credentials.get('api_key', '')}"}


def _parse_base_ids(value: Any) -> set[str]:
    if value is None:
        return set()
    if not isinstance(value, list):
        raise ValueError("base_ids must be an array of strings")
    result: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError("base_ids must contain only strings")
        cleaned = item.strip()
        if cleaned:
            result.add(cleaned)
    return result


def _parse_max_bases(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("max_bases must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_bases must be an integer") from exc
    if parsed < 1 or parsed > _MAX_BASE_LIMIT:
        raise ValueError(f"max_bases must be between 1 and {_MAX_BASE_LIMIT}")
    return parsed


__all__ = ["AirtableSource"]
