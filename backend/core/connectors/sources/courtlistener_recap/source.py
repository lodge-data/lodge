"""Registered CourtListener RECAP connector source."""

from __future__ import annotations

import asyncio
from typing import Any, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, Stream
from backend.core.connectors.sources.courtlistener_recap.config import (
    CourtListenerRECAPConfigError,
    _api_url_for_resource,
    _headers,
    _normalize_config,
    _normalize_credentials,
    _params,
    _stringify,
)
from backend.core.connectors.sources.courtlistener_recap.records import (
    _record_id,
    _results,
    _title_for_record,
)
from backend.core.connectors.sources.courtlistener_recap.spec import (
    courtlistener_recap_config_spec,
)
from backend.core.connectors.sources.courtlistener_recap.stream import (
    CourtListenerRECAPStream,
)
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import (
    DEFAULT_TRANSIENT_HTTP_STATUS_CODES,
    DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS,
    httpx_request_with_retries,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec


@SourceRegistry.register
class CourtListenerRECAPSource(Source):
    connector_type: ClassVar[str] = "courtlistener_recap"
    OUTPUT_KINDS = ("documents",)
    SCOPE_FIELDS: ClassVar[list[str]] = [
        "resource",
        "court_id",
        "docket_id",
        "docket_number",
        "case_name",
        "docket_entry_id",
        "recap_document_id",
        "pacer_doc_id",
        "pacer_doc_ids",
        "document_number",
        "attachment_number",
        "date_modified_on_or_after",
        "date_modified_on_or_before",
        "date_filed_on_or_after",
        "date_filed_on_or_before",
        "advanced_filters",
        "include_plain_text",
        "require_plain_text",
    ]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials=credentials, config=config)
        self.normalized_config = _normalize_config(config)
        self.normalized_credentials = _normalize_credentials(credentials)
        self.resource = str(self.normalized_config["resource"])
        self.max_records_per_sync = int(self.normalized_config["max_records_per_sync"])
        self.require_plain_text = bool(self.normalized_config["require_plain_text"])

    @classmethod
    def spec(cls) -> ConfigSpec:
        return courtlistener_recap_config_spec(cls.connector_type)

    def streams(self) -> list[Stream]:
        return [CourtListenerRECAPStream(self)]

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            self.fetch_page_sync(
                _api_url_for_resource(self.resource),
                {**_params(self.normalized_config), "page_size": 1},
            )
        except Exception as exc:  # noqa: BLE001 - Source contract: never raise
            return False, truncate_error_message(exc)
        return True, None

    def fetch_page_sync(self, url: str, params: Optional[dict[str, Any]]) -> dict[str, Any]:
        with httpx.Client(
            timeout=float(self.normalized_config["request_timeout_seconds"]),
            headers=_headers(self.normalized_config, self.normalized_credentials),
            follow_redirects=False,
        ) as client:
            response = httpx_request_with_retries(
                client,
                "GET",
                url,
                max_attempts=int(self.normalized_config["request_retry_max_attempts"]),
                base_delay_seconds=float(
                    self.normalized_config["request_retry_base_delay_seconds"]
                ),
                max_delay_seconds=float(self.normalized_config["request_retry_max_delay_seconds"]),
                retry_status_codes=DEFAULT_TRANSIENT_HTTP_STATUS_CODES,
                retry_exceptions=DEFAULT_TRANSIENT_HTTPX_EXCEPTIONS,
                params=params or None,
            )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise CourtListenerRECAPConfigError("CourtListener response was not a JSON object.")
        return payload

    async def preview_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        streams: list[Stream],
    ) -> dict[str, Any]:
        del session_factory, connector, streams
        payload = await asyncio.to_thread(
            self.fetch_page_sync,
            _api_url_for_resource(self.resource),
            {**_params(self.normalized_config), "page_size": min(self.max_records_per_sync, 10)},
        )
        records = [
            {
                "id": _record_id(self.resource, row),
                "title": _title_for_record(self.resource, row),
                "subtitle": _stringify(row.get("date_modified"))
                or _stringify(row.get("date_filed"))
                or self.resource,
                "stream_name": "courtlistener_recap",
            }
            for row in _results(payload)[:10]
        ]
        return {
            "status": "record_preview",
            "connector_type": self.connector_type,
            "stream_name": "courtlistener_recap",
            "query": {
                "resource": self.resource,
                "params": self.normalized_config["query_params"],
                "sample_limit": 10,
            },
            "totals": {
                "records_found": len(records),
                "records_to_process": len(records),
                "records_to_skip": 0,
                "sample_records": len(records),
                "context_label": "CourtListener resource",
                "context_count": 1,
                "context_note": self.resource,
            },
            "records": records,
            "warnings": [],
        }

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, CourtListenerRECAPConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            if status == 429:
                return ConnectorError.from_kind(
                    ConnectorErrorKind.RATE_LIMITED,
                    message=truncate_error_message(exc),
                    is_terminal=False,
                )
            return classify_http_status_error(exc, default_4xx=ConnectorErrorKind.CONFIG_INVALID)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )
