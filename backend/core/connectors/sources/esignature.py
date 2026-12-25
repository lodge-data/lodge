"""Shared runtime for e-signature sources (DocuSign, Dropbox Sign).

Each sync accumulates complete keyed rows per table and commits them once the
streams drain; signed PDFs are stored as project files as soon as a request
completes. A provider event dispatch rereads only the requests its events
name, from the provider's API, so a table never reflects an event's claim
that the provider itself does not confirm.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, ClassVar

from backend.core.connectors.providers.http import ProviderError
from backend.core.connectors.providers.signed_documents import (
    store_signed_pdf,
    stored_documents,
)
from backend.core.connectors.sources.base import Source, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.errors import ConnectorError
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.connectors.webhooks.stream import (
    dispatched_event_ids,
    inbox_events,
    mark_processed,
)

EVENTS_TABLE = "events"


class ESignatureSource(Source):
    OUTPUT_KINDS = ("tables",)
    DEFAULT_ENTITY_MODEL = "row_per_entity"
    PROVIDER: ClassVar[str]
    ERROR: ClassVar[type[ProviderError]]
    # table name -> (display suffix, key columns)
    TABLES: ClassVar[dict[str, tuple[str, list[str]]]]

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self.webhook_enabled = config.get("webhook_enabled", False)
        self.download_documents = config.get("download_documents", True)
        if not isinstance(self.webhook_enabled, bool) or not isinstance(
            self.download_documents, bool
        ):
            raise ValueError("Event and document settings must be true or false.")
        self.actor_id = credentials.get("__lodge_actor_id")
        self.background = bool(credentials.get("__lodge_background"))
        self.rows: dict[str, list[dict[str, Any]]] = {}
        self.cancel: Callable[[], bool] | None = None
        self.event_ids: list[str] | None = None
        self._session_factory: Any = None
        self._connector: Any = None

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self._session_factory, self._connector = session_factory, connector
        self.client = self.make_client(session_factory, connector)

    def make_client(self, session_factory: Any, connector: Any) -> Any:
        raise NotImplementedError

    def set_cancel_checker(self, checker: Callable[[], bool] | None) -> None:
        self.cancel = checker

    def set_runtime_context(self, context: dict | None) -> None:
        try:
            self.event_ids = dispatched_event_ids(context, enabled=self.webhook_enabled)
        except ValueError as exc:
            raise self.ERROR(str(exc)) from None

    def check_cancelled(self) -> None:
        if self.cancel is not None and self.cancel():
            raise self.ERROR(f"{self.PROVIDER} sync cancelled.")

    def runtime(self) -> Any:
        if self._session_factory is None:
            raise self.ERROR(f"{self.PROVIDER} connection runtime is unavailable.")
        return self.client

    # -- provider hooks ---------------------------------------------------
    def request_rows(self, request: dict[str, Any], document_id: str | None) -> None:
        """Append the request's rows (main table plus children) to ``self.rows``."""
        raise NotImplementedError

    def completed_id(self, request: dict[str, Any]) -> str | None:
        """The request's ID when its signed document is final, else None."""
        raise NotImplementedError

    def document_title(self, request: dict[str, Any]) -> str:
        raise NotImplementedError

    def download(self, request_id: str) -> bytes:
        raise NotImplementedError

    def fetch_request(self, request_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def event_row(self, event: Any, payload: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        """The events-table row and the request it names (None for setup tests)."""
        raise NotImplementedError

    # -- shared behavior --------------------------------------------------
    def absorb(self, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Store newly completed documents, then record every request's rows."""
        completed = [rid for rid in map(self.completed_id, requests) if rid]
        documents = (
            stored_documents(self._session_factory, self._connector, completed)
            if self.download_documents
            else {}
        )
        main = next(iter(self.TABLES))
        start = len(self.rows.get(main, []))
        for request in requests:
            self.check_cancelled()
            request_id = self.completed_id(request)
            document_id = None
            if self.download_documents and request_id:
                document_id = documents.get(request_id) or store_signed_pdf(
                    self._session_factory,
                    self._connector,
                    provider=self.connector_type,
                    record_id=request_id,
                    title=self.document_title(request),
                    data=self.download(request_id),
                )
            self.request_rows(request, document_id)
        return self.rows.get(main, [])[start:]

    def materialized_source_path(self, stream: Stream) -> str:
        return f"{self.connector_type}:{stream.name}"

    def finalize_sync(
        self, *, session_factory: Any, connector: Any, processed_document_ids: list[Any]
    ) -> dict[str, Any]:
        tables = []
        for name, (label, keys) in {**self.TABLES, EVENTS_TABLE: ("events", ["event_id"])}.items():
            rows = self.rows.get(name, [])
            if rows:
                self.check_cancelled()
                tables.append(
                    commit_tabular_table(
                        session_factory=session_factory,
                        connector=connector,
                        rows=rows,
                        display_name=f"{self.PROVIDER} {label}",
                        source_path=f"{self.connector_type}:{name}",
                        key_columns=keys,
                    )
                )
        if self.event_ids:
            if len(self.rows.get(EVENTS_TABLE, [])) != len(self.event_ids):
                raise self.ERROR("Event batch is incomplete; receipts were not acknowledged.")
            mark_processed(session_factory, connector, self.event_ids)
        self.rows.clear()
        return {self.connector_type: {"tables": tables}}

    def categorize_error(self, exc: BaseException) -> ConnectorError:  # type: ignore[override]
        if isinstance(exc, ProviderError):
            return exc.connector_error()
        return Source.categorize_error(exc)

    def streams(self) -> list[Stream]:
        if self.event_ids is not None:
            return [EventStream(self)]
        return self.listing_streams()

    def listing_streams(self) -> list[Stream]:
        raise NotImplementedError

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        names = [f"{cls.PROVIDER} {label}" for label, _ in cls.TABLES.values()]
        return names + ([f"{cls.PROVIDER} events"] if config.get("webhook_enabled") else [])


class EventStream(Stream):
    """Provider events named by a dispatch, each confirmed by rereading its request."""

    name = EVENTS_TABLE
    primary_key = "event_id"
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source: ESignatureSource) -> None:
        self.source = source

    async def read_records(self, sync_mode: SyncMode, stream_state: dict | None = None):
        source = self.source
        source.runtime()
        try:
            events = await asyncio.to_thread(
                inbox_events, source._session_factory, source._connector, source.event_ids
            )
        except LookupError as exc:
            raise source.ERROR(str(exc)) from None
        named: list[str] = []
        for event in events:
            source.check_cancelled()
            row, request_id = source.event_row(event, json.loads(event.raw_body))
            source.rows.setdefault(EVENTS_TABLE, []).append(row)
            if request_id and request_id not in named:
                named.append(request_id)
            yield StreamRecord(data=row)
        for request_id in named:
            source.check_cancelled()
            request = await asyncio.to_thread(source.fetch_request, request_id)
            await asyncio.to_thread(source.absorb, [request])


__all__ = ["ESignatureSource", "EventStream"]
