"""Guarded read-only API transport and keyed table ingestion for manufacturing feeds."""

from __future__ import annotations

import asyncio
import json
from abc import abstractmethod
from collections.abc import AsyncGenerator, Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
from lodge_egress import EgressError, fetch, is_public_http_url

from backend.core.connectors.sources.base import Source, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    parse_retry_after,
)
from backend.core.connectors.sources.tabular_sync import commit_tabular_table


class ManufacturingApiError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def required_text(values: dict, key: str) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value.strip() or any(c in value for c in "\r\n"):
        raise ValueError(f"{key} must be a non-empty single-line string")
    return value


def https_endpoint(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or "\\" in value
        or any(c.isspace() for c in value)
    ):
        raise ValueError(
            "Use an HTTPS endpoint without credentials, query parameters, or fragments"
        )
    _ = parts.port  # Validate the port before any request.
    return value.rstrip("/")


class ReadOnlyApi:
    """Credentials never follow redirects or leave the configured endpoint scope."""

    def __init__(self, endpoint: str, headers: dict[str, str], *, subtree: bool = False):
        self.endpoint = https_endpoint(endpoint)
        self.headers = {"Accept": "application/json", **headers}
        self.subtree = subtree
        self.cancel: Callable[[], bool] | None = None
        # Headers read fresh before every request, for sign-ins whose token
        # is renewed while a sync runs.
        self.auth: Callable[[], dict[str, str]] | None = None

    def check_cancelled(self) -> None:
        if self.cancel and self.cancel():
            from backend.core.connectors.runtime import SyncCancelledError

            raise SyncCancelledError()

    def authorizes(self, url: str) -> bool:
        base, target = urlsplit(self.endpoint), urlsplit(url)
        path_matches = target.path == base.path or (
            self.subtree and target.path.startswith(base.path + "/")
        )
        return bool(
            target.scheme == "https"
            and target.netloc == base.netloc
            and not target.fragment
            and path_matches
            and is_public_http_url(url)
        )

    def get(self, url: str) -> Any:
        return self.get_with_headers(url)[0]

    def get_with_headers(self, url: str) -> tuple[Any, Any]:
        """The parsed JSON body and the response headers."""
        self.check_cancelled()
        try:
            result = fetch(
                url,
                authorizer=self.authorizes,
                headers={**self.headers, **(self.auth() if self.auth else {})},
                method="GET",
                max_redirects=0,
                max_bytes=32 * 1024 * 1024,
                timeout_seconds=30,
                deadline_seconds=30,
                reuse_connections=True,
            )
        except httpx.TransportError:
            raise ManufacturingApiError("API network request failed; retry the sync") from None
        except EgressError:
            raise ManufacturingApiError(
                "API request blocked: use a directly reachable public HTTPS endpoint "
                "without redirects"
            ) from None
        self.check_cancelled()
        if result.status != 200:
            raise ManufacturingApiError(
                f"API returned HTTP {result.status}",
                status=result.status,
                retry_after=parse_retry_after(result.headers),
            )
        if result.truncated:
            raise ManufacturingApiError(
                "API response exceeded 32 MiB; no truncated page was ingested"
            )
        try:
            return json.loads(result.body), result.headers
        except (ValueError, UnicodeDecodeError):
            raise ManufacturingApiError("API response was not valid JSON") from None


class ManufacturingTableSource(Source):
    OUTPUT_KINDS = ("tables",)
    RESTARTS_FROM_BEGINNING = True
    DEFAULT_ENTITY_MODEL = "row_per_entity"
    api: ReadOnlyApi
    stream_names: list[str]

    def __init__(self, credentials: dict, config: dict):
        super().__init__(credentials, config)
        self._session_factory: Any = None
        self._connector: Any = None
        self._tables: dict[str, dict] = {}
        # Notes for the operator about a sync that still succeeded, such as
        # data the login was not allowed to read. Each is {"code", "message"};
        # they reach the connection's last_sync_summary as ``warnings``.
        self.sync_warnings: list[dict[str, str]] = []
        self._webhook_event_ids: list[str] | None = None
        if self.receives_webhooks(config):
            self.validate_webhook_credentials(credentials)

    def validate_webhook_credentials(self, credentials: dict) -> None:
        from backend.core.connectors.webhooks.signatures import signing_key

        signing_key(credentials.get("webhook_signing_secret", ""))

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self._session_factory, self._connector = session_factory, connector

    def set_cancel_checker(self, checker: Callable[[], bool] | None) -> None:
        self.api.cancel = checker

    def set_runtime_context(self, context: dict | None) -> None:
        if context is not None and "webhook_event_ids" in context:
            ids = context["webhook_event_ids"]
            if (
                not self.receives_webhooks(self.config)
                or not isinstance(ids, list)
                or not ids
                or len(ids) > 500
                or any(not isinstance(value, str) or len(value) != 64 for value in ids)
                or len(set(ids)) != len(ids)
            ):
                raise ManufacturingApiError("Invalid or disabled webhook dispatch")
            self._webhook_event_ids = ids

    def streams(self) -> list[Stream]:
        if self._webhook_event_ids is not None:
            from backend.core.connectors.webhooks.stream import WebhookEventStream

            return [WebhookEventStream(self)]
        return [ManufacturingTableStream(self, name) for name in self.stream_names]

    @abstractmethod
    def keys(self, name: str) -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def source_path(self, name: str) -> str:
        raise NotImplementedError

    @abstractmethod
    def records(self, name: str) -> AsyncGenerator[dict[str, Any], None]:
        raise NotImplementedError

    def materialized_source_path(self, stream: Stream) -> str:
        if stream.name == "webhook_events":
            from backend.core.connectors.webhooks.stream import event_source_path

            return event_source_path(self)
        return self.source_path(stream.name)

    def _commit(self, name: str, rows: list[dict]) -> None:
        if not rows:
            return
        self.api.check_cancelled()
        if self._session_factory is None:
            raise ManufacturingApiError("Connector runtime must be bound before syncing")
        summary = commit_tabular_table(
            session_factory=self._session_factory,
            connector=self._connector,
            rows=rows,
            display_name=f"{self.spec().display_name} {name}",
            source_path=self.source_path(name),
            key_columns=self.keys(name),
        )
        prior = self._tables.get(name, {})
        self._tables[name] = {**summary, "rows": prior.get("rows", 0) + len(rows)}

    def finalize_sync(self, *, session_factory, connector, processed_document_ids) -> dict:
        if self._webhook_event_ids is not None:
            from backend.core.connectors.webhooks.stream import acknowledge_events

            self.api.check_cancelled()
            if self._tables.get("webhook_events", {}).get("rows") != len(self._webhook_event_ids):
                raise ManufacturingApiError(
                    "Webhook batch is incomplete; receipts were not acknowledged"
                )
            acknowledge_events(self)
        details: dict[str, Any] = {self.connector_type: {"tables": list(self._tables.values())}}
        if self.sync_warnings:
            details["warnings"] = list(self.sync_warnings)
        return details

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        if not isinstance(exc, ManufacturingApiError):
            return Source.categorize_error(exc)
        kind = ConnectorErrorKind.SCHEMA_MISMATCH
        if exc.status == 401:
            kind = ConnectorErrorKind.AUTH_REVOKED
        elif exc.status == 403:
            kind = ConnectorErrorKind.PERMISSION_DRIFT
        elif exc.status == 404:
            # A configured board, channel or record is gone or unshared; the
            # columns did not change.
            kind = ConnectorErrorKind.FOLDER_NOT_FOUND
        elif exc.status == 429:
            kind = ConnectorErrorKind.RATE_LIMITED
        elif exc.status >= 500:
            kind = ConnectorErrorKind.UPSTREAM_5XX
        elif "network request failed" in str(exc):
            kind = ConnectorErrorKind.NETWORK
        return ConnectorError.from_kind(kind, message=str(exc), retry_after=exc.retry_after)

    async def preview_sync(self, *, session_factory, connector, streams) -> dict:
        records = []
        for stream in streams:
            iterator = self.records(stream.name)
            try:
                count = 0
                async for row in iterator:
                    validate_row(row, self.keys(stream.name))
                    identity = [row[key] for key in self.keys(stream.name)]
                    records.append(
                        {
                            "id": json.dumps(identity, ensure_ascii=False),
                            "title": " / ".join(str(value) for value in identity),
                            "subtitle": f"{len(row)} fields",
                            "stream_name": stream.name,
                            "data": row,
                        }
                    )
                    count += 1
                    if count == 5:
                        break
            finally:
                await iterator.aclose()
        return {
            "status": "record_preview",
            "connector_type": self.connector_type,
            "stream_name": ", ".join(stream.name for stream in streams),
            "query": {"streams": [stream.name for stream in streams], "sample_limit_per_stream": 5},
            "records": records,
            "totals": {
                "sample_records": len(records),
                "records_found": len(records),
                "records_to_process": len(records),
                "records_to_skip": 0,
                "context_label": "Streams",
                "context_count": len(streams),
                "context_note": "sampled",
            },
            "warnings": [
                "Preview shows up to five complete records per stream. Sync reads all records."
            ],
        }


def validate_row(row: Any, keys: list[str]) -> None:
    if not isinstance(row, dict) or not all(isinstance(k, str) for k in row):
        raise ManufacturingApiError("API records must be objects with named fields")
    if any(
        key not in row
        or row[key] is None
        or isinstance(row[key], (dict, list, bool))
        or row[key] == ""
        for key in keys
    ):
        raise ManufacturingApiError("API record has a missing or invalid configured primary key")


class ManufacturingTableStream(Stream):
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source: ManufacturingTableSource, name: str):
        self.source = source
        self.name = name  # type: ignore[misc]
        self.primary_key = source.keys(name)  # type: ignore[misc]

    async def read_records(self, sync_mode: SyncMode, stream_state: dict | None = None):
        # Replay complete reads: /new indexes do not report edits to old records.
        # No cursor advances before the governed table transactions commit.
        rows = []
        buffered_bytes = 0
        async for record in self.source.records(self.name):
            self.source.api.check_cancelled()
            validate_row(record, self.source.keys(self.name))
            row = {
                key: json.dumps(value, ensure_ascii=False, allow_nan=False)
                if isinstance(value, (dict, list))
                else value
                for key, value in record.items()
            }
            if "_lodge_source_json" in record:
                raise ManufacturingApiError("API field collides with _lodge_source_json")
            row["_lodge_source_json"] = json.dumps(record, ensure_ascii=False, allow_nan=False)
            rows.append(row)
            buffered_bytes += len(row["_lodge_source_json"].encode("utf-8"))
            if len(rows) == 500 or buffered_bytes >= 4 * 1024 * 1024:
                await asyncio.to_thread(self.source._commit, self.name, rows)
                rows = []
                buffered_bytes = 0
            # The worker reserves top-level status/error for ingestion outcomes.
            # A provider's business status must never be mistaken for one.
            yield StreamRecord(data={"source_record": row})
        await asyncio.to_thread(self.source._commit, self.name, rows)
