"""Small HTTP JSON connector helper for simple paginated API sources."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Optional

import requests

from backend.core.connectors.sources.base import (
    Source,
    SourceOutputKind,
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    parse_retry_after,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import requests_request_with_retries
from backend.core.connectors.sources.spec import ConfigSpec

JsonDict = dict[str, Any]
HeadersFactory = Callable[["HttpJsonSource"], dict[str, str]]
BodyFactory = Callable[[Optional[str]], JsonDict]
_PREVIEW_RECORDS_PER_STREAM = 10


@dataclass(frozen=True)
class HttpJsonStreamSpec:
    name: str
    method: str
    url: str
    record_path: Sequence[str]
    primary_key: str | list[str]
    cursor_field: Optional[str] = None
    base_params: JsonDict = field(default_factory=dict)
    body_factory: Optional[BodyFactory] = None
    page_size_param: Optional[str] = None
    page_size: Optional[int] = None
    cursor_param: Optional[str] = None
    cursor_location: str = "query"
    next_cursor_field: Optional[str] = None
    has_more_field: Optional[str] = None
    minimum_cursor_config_field: Optional[str] = None
    stop_when_cursor_reached: bool = False
    max_records: Optional[int] = None


class HttpJsonSource(Source):
    """Base class for compact JSON APIs with static stream definitions."""

    OUTPUT_KINDS: ClassVar[tuple[SourceOutputKind, ...]] = ("documents",)
    _DISPLAY_NAME: ClassVar[str]
    _DOCUMENTATION_URL: ClassVar[Optional[str]] = None
    _OAUTH_PROVIDER_KEY: ClassVar[Optional[str]] = None
    _CONFIG_SCHEMA: ClassVar[JsonDict] = {"type": "object", "properties": {}}
    _CREDENTIALS_SCHEMA: ClassVar[JsonDict] = {"type": "object", "properties": {}}
    _STREAMS: ClassVar[tuple[HttpJsonStreamSpec, ...]]
    _CHECK_STREAM: ClassVar[str]
    _TIMEOUT_SECONDS: ClassVar[float] = 20.0

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=cls._DISPLAY_NAME,
            documentation_url=cls._DOCUMENTATION_URL,
            config_schema=cls._CONFIG_SCHEMA,
            credentials_schema=cls._CREDENTIALS_SCHEMA,
            supports_oauth=cls._OAUTH_PROVIDER_KEY is not None,
            oauth_provider_key=cls._OAUTH_PROVIDER_KEY,
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            stream_spec = self._stream_spec(self._CHECK_STREAM)
            self._fetch_page(stream_spec, cursor=None)
        except Exception as exc:  # noqa: BLE001 - Source contract: never raise
            return False, truncate_error_message(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [HttpJsonStream(source=self, spec=stream_spec) for stream_spec in self._STREAMS]

    async def preview_sync(
        self,
        *,
        session_factory: Callable[[], Any],
        connector: Any,
        streams: list[Stream],
    ) -> dict[str, Any]:
        """Return a bounded sample preview for native HTTP JSON streams."""
        del session_factory, connector

        preview_records: list[dict[str, str]] = []
        stream_names: list[str] = []
        warnings: list[str] = []
        total_sampled = 0
        for stream in streams:
            stream_names.append(stream.name)
            stream_sampled = 0
            async for record in stream.read_records(
                sync_mode=SyncMode.FULL_REFRESH,
                stream_state=None,
            ):
                preview_records.append(_preview_record(record.data, stream_name=stream.name))
                stream_sampled += 1
                total_sampled += 1
                if stream_sampled >= _PREVIEW_RECORDS_PER_STREAM:
                    warnings.append(
                        f"{stream.name} preview shows the first "
                        f"{_PREVIEW_RECORDS_PER_STREAM} records."
                    )
                    break

        return {
            "status": "record_preview",
            "connector_type": self.connector_type,
            "stream_name": _preview_stream_name(stream_names),
            "query": {
                "streams": stream_names,
                "sample_limit_per_stream": _PREVIEW_RECORDS_PER_STREAM,
            },
            "totals": {
                "records_found": total_sampled,
                "records_to_process": total_sampled,
                "records_to_skip": 0,
                "sample_records": len(preview_records),
                "context_label": "Streams",
                "context_count": len(stream_names),
                "context_note": "sampled",
            },
            "records": preview_records,
            "warnings": warnings,
        }

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, requests.HTTPError):
            response = exc.response
            status_code = response.status_code if response is not None else None
            if status_code == 429:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.RATE_LIMITED,
                    message=truncate_error_message(exc),
                    retry_after=parse_retry_after(response.headers if response is not None else {}),
                    is_terminal=False,
                )
            if status_code in {401, 403, 404, 422}:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.CONFIG_INVALID,
                    message=truncate_error_message(exc),
                )
            if status_code is not None and status_code >= 500:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.UPSTREAM_5XX,
                    message=truncate_error_message(exc),
                    is_terminal=False,
                )
        if isinstance(exc, requests.RequestException):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )

    def _headers(self) -> dict[str, str]:
        return {}

    def _fetch_page(self, stream_spec: HttpJsonStreamSpec, *, cursor: Optional[str]) -> JsonDict:
        params = dict(stream_spec.base_params)
        body = stream_spec.body_factory(cursor) if stream_spec.body_factory else None
        if stream_spec.page_size_param and stream_spec.page_size is not None:
            target = body if stream_spec.cursor_location == "body_json" else params
            if target is not None:
                target[stream_spec.page_size_param] = stream_spec.page_size
        if cursor and stream_spec.cursor_param:
            target = body if stream_spec.cursor_location == "body_json" else params
            if target is not None:
                target[stream_spec.cursor_param] = cursor
        response = requests_request_with_retries(
            stream_spec.method,
            stream_spec.url,
            headers=self._headers(),
            params=params or None,
            json=body,
            timeout=self._TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"{stream_spec.name} response was not a JSON object")
        return payload

    def _stream_spec(self, name: str) -> HttpJsonStreamSpec:
        for stream_spec in self._STREAMS:
            if stream_spec.name == name:
                return stream_spec
        raise LookupError(f"unknown stream {name!r}")


class HttpJsonStream(Stream):
    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: HttpJsonSource, spec: HttpJsonStreamSpec) -> None:
        self._source = source
        self._spec = spec
        self.name = spec.name  # type: ignore[misc]
        self.primary_key = spec.primary_key  # type: ignore[misc]
        self.cursor_field = spec.cursor_field  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        cursor: Optional[str] = None
        state_cursor = self._initial_cursor(stream_state)
        yielded = 0
        while True:
            payload = await asyncio.to_thread(self._source._fetch_page, self._spec, cursor=cursor)
            for record in _records_at_path(payload, self._spec.record_path):
                if not isinstance(record, dict):
                    continue
                if self._should_skip_record(record, sync_mode, state_cursor):
                    if self._spec.stop_when_cursor_reached:
                        return
                    continue
                yield StreamRecord(data=dict(record))
                yielded += 1
                if self._spec.max_records is not None and yielded >= self._spec.max_records:
                    return
            next_cursor = _next_cursor(payload, self._spec)
            if not next_cursor:
                break
            cursor = next_cursor

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        current = dict(current_stream_state or {})
        if not self._spec.cursor_field:
            return current
        next_value = latest_record_data.get(self._spec.cursor_field)
        if next_value is None:
            return current
        current_value = current.get(self._spec.cursor_field)
        if current_value is None or str(next_value) > str(current_value):
            current[self._spec.cursor_field] = next_value
        return current

    def _should_skip_record(
        self,
        record: JsonDict,
        sync_mode: SyncMode,
        state_cursor: str,
    ) -> bool:
        if sync_mode != SyncMode.INCREMENTAL or not self._spec.cursor_field or not state_cursor:
            return False
        value = record.get(self._spec.cursor_field)
        return value is not None and str(value) <= state_cursor

    def _initial_cursor(self, stream_state: Optional[dict[str, Any]]) -> str:
        if not self._spec.cursor_field:
            return ""
        state_value = (stream_state or {}).get(self._spec.cursor_field)
        if state_value is not None:
            return str(state_value)
        if self._spec.minimum_cursor_config_field:
            config_value = self._source.config.get(self._spec.minimum_cursor_config_field)
            if config_value is not None:
                return str(config_value)
        return ""


def _records_at_path(payload: JsonDict, path: Sequence[str]) -> list[Any]:
    value: Any = payload
    for key in path:
        if not isinstance(value, dict):
            return []
        value = value.get(key)
    return value if isinstance(value, list) else []


def _next_cursor(payload: JsonDict, spec: HttpJsonStreamSpec) -> Optional[str]:
    if spec.has_more_field and not payload.get(spec.has_more_field):
        return None
    if not spec.next_cursor_field:
        return None
    value = payload.get(spec.next_cursor_field)
    if value is None:
        return None
    text = str(value)
    return text if text else None


def _preview_record(data: JsonDict, *, stream_name: str) -> dict[str, str]:
    record_id = _preview_value(data, "id", "key", "uuid") or _preview_title(data)
    title = _preview_title(data)
    subtitle = _preview_subtitle(data)
    return {
        "id": record_id,
        "title": title,
        "subtitle": subtitle,
        "stream_name": stream_name,
    }


def _preview_title(data: JsonDict) -> str:
    direct = _preview_value(data, "name", "title", "display_name")
    if direct:
        return direct
    notion_title = _notion_title(data)
    if notion_title:
        return notion_title
    return _preview_value(data, "id") or "Untitled record"


def _preview_subtitle(data: JsonDict) -> str:
    parts = [
        _preview_value(data, "object", "type", "permissionLevel"),
        _preview_value(data, "last_edited_time", "updated_at", "created_time", "createdTime"),
        _preview_value(data, "id"),
    ]
    return " · ".join(part for part in parts if part) or "Record"


def _preview_value(data: JsonDict, *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _notion_title(data: JsonDict) -> str:
    properties = data.get("properties")
    if not isinstance(properties, dict):
        return ""
    for property_value in properties.values():
        if not isinstance(property_value, dict):
            continue
        title_items = property_value.get("title")
        if not isinstance(title_items, list):
            continue
        title = "".join(
            item.get("plain_text", "")
            for item in title_items
            if isinstance(item, dict) and isinstance(item.get("plain_text"), str)
        ).strip()
        if title:
            return title
    return ""


def _preview_stream_name(stream_names: list[str]) -> str:
    if not stream_names:
        return "records"
    if len(stream_names) == 1:
        return stream_names[0]
    return f"{len(stream_names)} streams"


__all__ = ["HttpJsonSource", "HttpJsonStream", "HttpJsonStreamSpec"]
