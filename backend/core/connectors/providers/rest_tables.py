"""Provider pages as keyed Lodge tables, committed in bounded batches.

``RestTableSource`` is the whole read side of a REST provider connector: a
subclass names its API, client, and readable object types, and says how to
prove the connection works.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any, ClassVar

from backend.core.connectors.providers.rest_api import (
    ProviderApi,
    ProviderApiError,
    ProviderClient,
    TokenReader,
    categorize,
    source_token_reader,
    unbound_token_reader,
)
from backend.core.connectors.sources.base import Source, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.errors import ConnectorError
from backend.core.connectors.sources.spec import ConfigSpec, SetupGuide
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

# Bounded by bytes first: wide CRM records reach the byte limit well before
# the row limit.
COMMIT_ROWS = 5000
COMMIT_BYTES = 16 * 1024 * 1024
SOURCE_JSON_COLUMN = "_lodge_source_json"


def table_row(record: dict[str, Any]) -> dict[str, Any]:
    """Nested values become JSON text; the complete record is kept beside them."""
    if SOURCE_JSON_COLUMN in record:
        raise ValueError(f"Provider field collides with {SOURCE_JSON_COLUMN}")
    row = {
        key: json.dumps(value, ensure_ascii=False, allow_nan=False)
        if isinstance(value, (dict, list))
        else value
        for key, value in record.items()
    }
    row[SOURCE_JSON_COLUMN] = json.dumps(record, ensure_ascii=False, allow_nan=False)
    return row


class KeyedTableSync:
    """Commit keyed rows in bounded batches and summarize the tables written."""

    def __init__(self, connector_type: str, display_name: str, *, key_column: str = "id") -> None:
        self.key_column = key_column
        self.connector_type = connector_type
        self.display_name = display_name
        self.session_factory: Any = None
        self.connector: Any = None
        self.cancel: Callable[[], bool] | None = None
        self.tables: dict[str, dict[str, Any]] = {}

    def check_cancelled(self) -> None:
        if self.cancel is not None and self.cancel():
            from backend.core.connectors.runtime import SyncCancelledError

            raise SyncCancelledError()

    def source_path(self, stream: str) -> str:
        return f"{self.connector_type}:{stream}"

    def commit(self, stream: str, label: str, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        if self.session_factory is None:
            raise RuntimeError("Connector runtime must be bound before syncing")
        summary = commit_tabular_table(
            session_factory=self.session_factory,
            connector=self.connector,
            rows=rows,
            display_name=f"{self.display_name} {label}",
            source_path=self.source_path(stream),
            key_columns=[self.key_column],
        )
        prior = self.tables.get(stream, {})
        self.tables[stream] = {**summary, "rows": prior.get("rows", 0) + len(rows)}

    def result(self) -> dict[str, Any]:
        return {self.connector_type: {"tables": list(self.tables.values())}}


PageReader = Callable[[str], AsyncIterator[list[dict[str, Any]]]]


class KeyedTableStream(Stream):
    """One provider object type read page by page into a table keyed by ``id``."""

    primary_key = "id"
    state_mode = "internal"
    emit_documents = False

    def __init__(self, sync: KeyedTableSync, name: str, label: str, pages: PageReader) -> None:
        self.sync = sync
        self.primary_key = sync.key_column  # type: ignore[misc]
        self.name = name  # type: ignore[misc]
        self.label = label
        self.pages = pages

    async def read_records(
        self, sync_mode: SyncMode, stream_state: dict | None = None
    ) -> AsyncIterator[StreamRecord]:
        # Every sync rereads all pages; rows commit in batches so a cancelled
        # or failed run leaves every completed batch readable.
        rows: list[dict[str, Any]] = []
        buffered = 0
        # Checked before the first request and after each page, so a
        # cancellation never waits for or spends another provider call.
        self.sync.check_cancelled()
        async for page in self.pages(self.name):
            for record in page:
                row = table_row(record)
                rows.append(row)
                buffered += len(row[SOURCE_JSON_COLUMN].encode("utf-8"))
                if len(rows) >= COMMIT_ROWS or buffered >= COMMIT_BYTES:
                    await asyncio.to_thread(self.sync.commit, self.name, self.label, rows)
                    rows, buffered = [], 0
                # Top-level status/error are reserved for ingestion outcomes.
                yield StreamRecord(data={"source_record": row})
            self.sync.check_cancelled()
        await asyncio.to_thread(self.sync.commit, self.name, self.label, rows)


async def preview(
    connector_type: str, streams: list[Stream], pages: PageReader, *, key_column: str = "id"
) -> dict[str, Any]:
    """Up to five complete records per selected stream, without writing anything."""
    records = []
    for stream in streams:
        iterator = pages(stream.name)
        try:
            page: list[dict[str, Any]] = await anext(iterator, [])
        finally:
            await iterator.aclose()  # type: ignore[attr-defined]
        for record in page[:5]:
            records.append(
                {
                    "id": str(record.get(key_column)),
                    "title": str(record.get(key_column)),
                    "subtitle": f"{len(record)} fields",
                    "stream_name": stream.name,
                    "data": record,
                }
            )
    return {
        "status": "record_preview",
        "connector_type": connector_type,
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


class RestTableSource(Source):
    """Every selected provider object type read in full into a keyed table."""

    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS = ["objects"]
    RESTARTS_FROM_BEGINNING = True
    api: ClassVar[ProviderApi]
    client_class: ClassVar[type[ProviderClient]]
    # Object type -> (table label, provider-specific detail).
    objects: ClassVar[dict[str, tuple[str, Any]]]
    default_objects: ClassVar[list[str]]
    documentation_url: ClassVar[str]
    objects_description: ClassVar[str]
    setup_guide: ClassVar[SetupGuide | None] = None

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self.selected = self.selected_objects(config)
        self.client = self.client_class(self.api, self.unbound_reader(credentials))
        self.sync = KeyedTableSync(self.connector_type, self.api.display_name)

    @classmethod
    def unbound_reader(cls, credentials: dict[str, Any]) -> TokenReader:
        """The token reader for a connection check made before the runtime is bound."""
        return unbound_token_reader(cls.api, credentials)

    def bound_reader(self, session_factory: Any, connector: Any) -> TokenReader:
        """The token reader for a sync: refreshed and grant-checked per request."""
        return source_token_reader(
            self.api, self.credentials, self.config, session_factory, connector
        )

    @classmethod
    def selected_objects(cls, config: dict[str, Any]) -> list[str]:
        # An empty selection means the connector default, as the setup form shows it.
        selected = config.get("objects") or cls.default_objects
        if not isinstance(selected, list) or any(name not in cls.objects for name in selected):
            raise ValueError(f"Select one or more supported {cls.api.display_name} record types.")
        return list(dict.fromkeys(selected))

    def probe(self) -> None:
        """One cheap request that proves the token reaches the connected account."""
        raise NotImplementedError

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self.client.close()
        self.client = self.client_class(
            self.api,
            self.bound_reader(session_factory, connector),
            connector_id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            session_factory=session_factory,
        )
        self.sync.session_factory, self.sync.connector = session_factory, connector

    def set_cancel_checker(self, checker: Callable[[], bool] | None) -> None:
        self.sync.cancel = checker

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            self.probe()
        except ProviderApiError as exc:
            return False, str(exc)
        return True, None

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        return categorize(exc) or Source.categorize_error(exc)

    def streams(self) -> list[Stream]:
        return [
            KeyedTableStream(self.sync, name, self.objects[name][0], self.client.pages)
            for name in self.selected
        ]

    def materialized_source_path(self, stream: Stream) -> str:
        return self.sync.source_path(stream.name)

    def finalize_sync(
        self, *, session_factory: Any, connector: Any, processed_document_ids: list[Any]
    ) -> dict[str, Any]:
        self.client.close()
        return self.sync.result()

    async def preview_sync(
        self, *, session_factory: Any, connector: Any, streams: list[Stream]
    ) -> dict[str, Any]:
        return await preview(self.connector_type, streams, self.client.pages)

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        try:
            selected = cls.selected_objects(config)
        except ValueError:
            return []
        return [f"{cls.api.display_name} {cls.objects[name][0]}" for name in selected]

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name=cls.api.display_name,
            documentation_url=cls.documentation_url,
            supports_oauth=True,
            oauth_provider_key=cls.connector_type,
            config_schema={
                "type": "object",
                "properties": {
                    "objects": {
                        "type": "array",
                        "title": "Record types",
                        "items": {"type": "string", "enum": list(cls.objects)},
                        "default": cls.default_objects,
                        "description": cls.objects_description,
                    },
                },
            },
            credentials_schema={"type": "object", "properties": {}},
            setup_guide=cls.setup_guide,
        )


__all__ = ["KeyedTableStream", "KeyedTableSync", "RestTableSource", "preview"]
