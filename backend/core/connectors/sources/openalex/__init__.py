"""OpenAlex connector.

The connector ingests a bounded subset of OpenAlex Works through the public API,
then materializes the same batch into Lodge documents or typed tables plus an
author coauthorship network.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable, Optional

import httpx
from sqlmodel import Session

from backend.core.connectors.sources.base import (
    ConfigSpec,
    ConnectorError,
    ConnectorErrorKind,
    Source,
    SourceOutputKind,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.errors import (
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import (
    async_httpx_request_with_retries,
    httpx_request_with_retries,
)
from backend.core.connectors.sources.openalex.materialize import materialize_openalex_batch
from backend.core.connectors.sources.openalex.normalize import (
    OpenAlexBatch,
    OpenAlexConfigError,
    compact_openalex_id,
)
from backend.core.connectors.sources.openalex.preview import (
    build_openalex_preview,
    empty_openalex_preview,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.models.connectors.configs import ConnectorConfig

OPENALEX_API_BASE = "https://api.openalex.org"


class OpenAlexWorksStream(Stream):
    name = "openalex_works"
    primary_key = "work_id"
    cursor_field = "updated_date"
    state_mode = "internal"

    def __init__(self, *, config: dict[str, Any], batch: OpenAlexBatch) -> None:
        self._config = _normalize_config(config)
        self._batch = batch
        self.emit_documents = not self._config["create_tables"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        emitted = 0
        cursor = "*"
        async with httpx.AsyncClient(timeout=30.0, headers=self._headers()) as client:
            while emitted < self._config["max_works"] and cursor:
                remaining = self._config["max_works"] - emitted
                response = await async_httpx_request_with_retries(
                    client,
                    "GET",
                    f"{OPENALEX_API_BASE}/works",
                    params=self._params(cursor=cursor, per_page=min(remaining, 100)),
                )
                response.raise_for_status()
                payload = response.json()
                results = payload.get("results") or []
                if not isinstance(results, list) or not results:
                    break
                for work in results:
                    if not isinstance(work, dict):
                        continue
                    document = self._batch.add_work(work)
                    emitted += 1
                    yield StreamRecord(data=document)
                    if emitted >= self._config["max_works"]:
                        break
                raw_meta = payload.get("meta")
                meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
                next_cursor = meta.get("next_cursor")
                cursor = next_cursor if isinstance(next_cursor, str) else ""

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        state = dict(current_stream_state or {})
        updated_date = latest_record_data.get("updated_date")
        if updated_date:
            state["last_updated_date"] = updated_date
        state["last_work_id"] = latest_record_data.get("work_id")
        state["synced_at"] = datetime.now(timezone.utc).isoformat()
        return state

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": "Lodge OpenAlex connector (mailto:admin@lodge.local)",
        }

    def _params(self, *, cursor: str, per_page: int) -> dict[str, str | int]:
        params: dict[str, str | int] = {
            "cursor": cursor,
            "per-page": per_page,
            "sort": "cited_by_count:desc",
            "select": (
                "id,doi,display_name,publication_year,publication_date,type,"
                "cited_by_count,open_access,authorships,primary_location,"
                "primary_topic,topics,referenced_works,abstract_inverted_index,updated_date"
            ),
        }
        query = self._config.get("query")
        if query:
            params["search"] = query
        filters = []
        if self._config.get("from_year"):
            filters.append(f"from_publication_date:{self._config['from_year']}-01-01")
        if self._config.get("to_year"):
            filters.append(f"to_publication_date:{self._config['to_year']}-12-31")
        if self._config.get("institution_id"):
            filters.append(f"institutions.id:{self._config['institution_id']}")
        if self._config.get("topic_id"):
            filters.append(f"topics.id:{self._config['topic_id']}")
        if filters:
            params["filter"] = ",".join(filters)
        mailto = self._config.get("mailto")
        if mailto:
            params["mailto"] = mailto
        return params


@SourceRegistry.register
class OpenAlexSource(Source):
    connector_type = "openalex"
    OUTPUT_KINDS = ("documents", "tables")
    # Each row is a work, author, or venue -- the canonical entity. No
    # latest-per-key semantics; revisions become new rows but each one
    # IS the entity at that point.
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials=credentials, config=config)
        self._config = _normalize_config(config)
        self._batch = OpenAlexBatch()

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            with httpx.Client(timeout=10.0) as client:
                response = httpx_request_with_retries(
                    client,
                    "GET",
                    f"{OPENALEX_API_BASE}/works",
                    params={"per-page": 1, "mailto": self._config.get("mailto") or None},
                )
                response.raise_for_status()
            return True, None
        except Exception as exc:  # noqa: BLE001
            return False, truncate_error_message(exc)

    def streams(self) -> list[Stream]:
        return [OpenAlexWorksStream(config=self._config, batch=self._batch)]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("create_tables", True)) else ("documents",)

    async def preview_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
        streams: list[Stream],
    ) -> dict[str, Any]:
        if not streams:
            return empty_openalex_preview(self._config, "OpenAlex source returned no streams.")

        stream = streams[0]
        if not isinstance(stream, OpenAlexWorksStream):
            return await super().preview_sync(
                session_factory=session_factory,
                connector=connector,
                streams=streams,
            )

        preview_batch = OpenAlexBatch()
        preview_stream = OpenAlexWorksStream(config=self._config, batch=preview_batch)
        records = [
            record
            async for record in preview_stream.read_records(
                SyncMode.INCREMENTAL,
                stream_state=None,
            )
        ]
        return build_openalex_preview(
            session_factory=session_factory,
            connector=connector,
            stream=stream,
            records=records,
            batch=preview_batch,
            config=self._config,
        )

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._config["create_tables"]:
            return {"openalex": {"tables_created": 0, "network_mapping_id": None}}
        if not self._batch.works:
            return {"openalex": {"tables_created": 0, "network_mapping_id": None}}

        with session_factory() as session:
            return materialize_openalex_batch(session, connector, self._batch)

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="OpenAlex",
            documentation_url="https://developers.openalex.org/api-reference/works",
            config_schema={
                "type": "object",
                "required": ["query", "max_works"],
                "properties": {
                    "query": {
                        "type": "string",
                        "title": "Search query",
                        "description": "OpenAlex works search query for the demo corpus subset.",
                        "default": "artificial intelligence governance",
                        "minLength": 1,
                        "maxLength": 256,
                    },
                    "from_year": {
                        "type": "integer",
                        "title": "From year",
                        "default": 2020,
                        "minimum": 1800,
                        "maximum": 2100,
                    },
                    "to_year": {
                        "type": "integer",
                        "title": "To year",
                        "default": 2026,
                        "minimum": 1800,
                        "maximum": 2100,
                    },
                    "max_works": {
                        "type": "integer",
                        "title": "Maximum works",
                        "description": "Bounded API subset size for one sync run.",
                        "default": 50,
                        "minimum": 1,
                        "maximum": 500,
                    },
                    "institution_id": {
                        "type": "string",
                        "title": "Institution ID",
                        "description": "Optional OpenAlex institution id, for example I27837315.",
                        "default": "",
                        "maxLength": 64,
                    },
                    "topic_id": {
                        "type": "string",
                        "title": "Topic ID",
                        "description": "Optional OpenAlex topic id.",
                        "default": "",
                        "maxLength": 64,
                    },
                    "mailto": {
                        "type": "string",
                        "title": "Contact email",
                        "description": "Optional email passed to OpenAlex for polite API usage.",
                        "default": "",
                        "format": "email",
                        "maxLength": 256,
                    },
                    "create_tables": {
                        "type": "boolean",
                        "title": "Create tables and network",
                        "default": True,
                    },
                },
            },
            credentials_schema={"type": "object", "properties": {}},
            supports_oauth=False,
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, OpenAlexConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            # OpenAlex treats every non-429 4xx as a config issue (the
            # operator's filter expression or entity id is malformed).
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


def _normalize_config(raw: dict[str, Any]) -> dict[str, Any]:
    config = dict(raw or {})
    max_works = _coerce_int(config.get("max_works") or 50, "max_works")
    if max_works < 1 or max_works > 500:
        raise OpenAlexConfigError("max_works must be between 1 and 500")
    from_year = _coerce_int(config.get("from_year") or 0, "from_year")
    to_year = _coerce_int(config.get("to_year") or 0, "to_year")
    if from_year and (from_year < 1800 or from_year > 2100):
        raise OpenAlexConfigError("from_year must be between 1800 and 2100")
    if to_year and (to_year < 1800 or to_year > 2100):
        raise OpenAlexConfigError("to_year must be between 1800 and 2100")
    if from_year and to_year and from_year > to_year:
        raise OpenAlexConfigError("from_year must be less than or equal to to_year")
    query = str(config.get("query") or "").strip()
    if not query:
        raise OpenAlexConfigError("query is required")
    if len(query) > 256:
        raise OpenAlexConfigError("query must be 256 characters or fewer")
    institution_id = compact_openalex_id(config.get("institution_id"))
    topic_id = compact_openalex_id(config.get("topic_id"))
    mailto = str(config.get("mailto") or "").strip()
    if len(institution_id) > 64:
        raise OpenAlexConfigError("institution_id must be 64 characters or fewer")
    if len(topic_id) > 64:
        raise OpenAlexConfigError("topic_id must be 64 characters or fewer")
    if len(mailto) > 256:
        raise OpenAlexConfigError("mailto must be 256 characters or fewer")
    return {
        "query": query,
        "from_year": from_year or None,
        "to_year": to_year or None,
        "max_works": max_works,
        "institution_id": institution_id,
        "topic_id": topic_id,
        "mailto": mailto,
        "create_tables": bool(config.get("create_tables", True)),
    }


def _coerce_int(value: Any, field_name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise OpenAlexConfigError(f"{field_name} must be an integer") from exc
