"""QuickBooks company records as complete, keyed Lodge tables."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from backend.core.connectors.providers.quickbooks.client import (
    ENTITIES,
    QuickBooksClient,
    QuickBooksError,
    company_identity,
)
from backend.core.connectors.sources.base import Source, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table


@SourceRegistry.register
class QuickBooksSource(Source):
    connector_type = "quickbooks"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS = ["entities"]
    RESTARTS_FROM_BEGINNING = True

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        company_identity(credentials)
        entities = config.get("entities", ["Account", "Vendor", "Purchase", "Bill"])
        if (
            not isinstance(entities, list)
            or not entities
            or any(e not in ENTITIES for e in entities)
        ):
            raise ValueError("Select one or more supported QuickBooks record types.")
        self.entities = list(dict.fromkeys(entities))
        self.actor_id = credentials.get("__lodge_actor_id")
        self.background = bool(credentials.get("__lodge_background"))
        self.client: QuickBooksClient | None = None
        self.rows: dict[str, list[dict]] = {}
        self.cancel: Callable[[], bool] | None = None

    def bind_runtime(self, *, session_factory: Any, connector: Any) -> None:
        self.client = QuickBooksClient(
            session_factory=session_factory,
            connector_id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            actor_id=self.actor_id,
            background=self.background,
        )

    def set_cancel_checker(self, checker: Callable[[], bool] | None) -> None:
        self.cancel = checker

    def check_connection(self) -> tuple[bool, str | None]:
        try:
            if self.client is None:
                raise QuickBooksError("Save and connect QuickBooks before testing the connection.")
            self.client.query_page("Account")
        except QuickBooksError as exc:
            return False, str(exc)
        return True, None

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        if not isinstance(exc, QuickBooksError):
            return Source.categorize_error(exc)
        kind = ConnectorErrorKind.UNKNOWN
        if exc.codes.intersection({"5020", "5030", "6190"}) or exc.status_code == 403:
            kind = ConnectorErrorKind.PERMISSION_DRIFT
        elif exc.status_code == 401:
            kind = ConnectorErrorKind.AUTH_REVOKED
        elif exc.status_code == 429:
            kind = ConnectorErrorKind.RATE_LIMITED
        elif exc.status_code is not None and exc.status_code >= 500:
            kind = ConnectorErrorKind.UPSTREAM_5XX
        elif exc.status_code == 400 or exc.codes:
            kind = ConnectorErrorKind.CONFIG_INVALID
        return ConnectorError.from_kind(kind, message=str(exc), retry_after=exc.retry_after)

    def streams(self) -> list[Stream]:
        return [QuickBooksStream(self, entity) for entity in self.entities]

    def materialized_source_path(self, stream: Stream) -> str:
        return f"quickbooks:{stream.name}"

    def finalize_sync(
        self, *, session_factory: Any, connector: Any, processed_document_ids: list[Any]
    ) -> dict[str, Any]:
        tables = []
        for entity, rows in self.rows.items():
            result = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=rows,
                display_name=f"QuickBooks {entity}",
                source_path=f"quickbooks:{entity}",
                key_columns=["Id"],
            )
            if result:
                tables.append(result)
        self.rows.clear()
        return {"quickbooks": {"tables": tables}}

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> list[str]:
        return list(config.get("entities", ["Account", "Vendor", "Purchase", "Bill"]))

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="QuickBooks Online",
            documentation_url="https://developer.intuit.com/app/developer/qbo/docs/api/accounting/all-entities/account",
            supports_oauth=True,
            oauth_provider_key="quickbooks",
            config_schema={
                "type": "object",
                "properties": {
                    "entities": {
                        "type": "array",
                        "title": "Record types",
                        "items": {"type": "string", "enum": list(ENTITIES)},
                        "description": "Read all selected company records into Lodge tables.",
                    },
                },
            },
            credentials_schema={"type": "object", "properties": {}},
        )


class QuickBooksStream(Stream):
    primary_key = "Id"
    state_mode = "internal"
    emit_documents = False

    def __init__(self, source: QuickBooksSource, entity: str) -> None:
        self.source = source
        self.name = entity  # type: ignore[misc]

    async def read_records(self, sync_mode: SyncMode, stream_state: dict | None = None):
        source = self.source
        if source.client is None:
            raise QuickBooksError("QuickBooks connection runtime is unavailable.")
        position = 1
        while True:
            if source.cancel and source.cancel():
                raise QuickBooksError("QuickBooks sync cancelled.")
            records = await asyncio.to_thread(source.client.query_page, self.name, position)
            for record in records:
                # Keep every nested field, including all transaction lines, in
                # lossless JSON strings suitable for tabular storage.
                row = {
                    key: json.dumps(value, ensure_ascii=False)
                    if isinstance(value, (dict, list))
                    else value
                    for key, value in record.items()
                }
                source.rows.setdefault(self.name, []).append(row)
                yield StreamRecord(data=row)
            if len(records) < 1000:
                return
            position += len(records)
