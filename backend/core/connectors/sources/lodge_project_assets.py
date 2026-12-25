"""Project-scoped Lodge asset inventory connector."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, ClassVar, Optional

from sqlmodel import Session, col, select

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
    truncate_error_message,
)
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.models.automation import AgentProjectAsset
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.tables.data_tables import DataTable

_DEFAULT_LOOKBACK_DAYS = 30
_MAX_LOOKBACK_DAYS = 3650
_DATATABLE_PASSTHROUGH_MODES = {"none", "all_matching", "latest_matching", "largest_matching"}


class LodgeProjectAssetsConfigError(ValueError):
    """Operator-supplied project asset inventory config is invalid."""


def _bounded_int(raw: Any, *, field_name: str, default: int, minimum: int, maximum: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise LodgeProjectAssetsConfigError(
            f"config.{field_name} must be an integer between {minimum} and {maximum}"
        )
    if raw < minimum or raw > maximum:
        raise LodgeProjectAssetsConfigError(
            f"config.{field_name} must be between {minimum} and {maximum}"
        )
    return raw


def _parse_bool(raw: Any, *, field_name: str, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise LodgeProjectAssetsConfigError(f"config.{field_name} must be a boolean")


def _choice(raw: Any, *, field_name: str, default: str, choices: set[str]) -> str:
    if raw is None:
        return default
    if not isinstance(raw, str):
        raise LodgeProjectAssetsConfigError(
            f"config.{field_name} must be one of: {', '.join(sorted(choices))}"
        )
    value = raw.strip()
    if value not in choices:
        raise LodgeProjectAssetsConfigError(
            f"config.{field_name} must be one of: {', '.join(sorted(choices))}"
        )
    return value


def _string_list(raw: Any, *, field_name: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LodgeProjectAssetsConfigError(f"config.{field_name} must be a list of strings")
    values: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise LodgeProjectAssetsConfigError(
                f"config.{field_name} entries must be strings"
            )
        value = item.strip()
        if value:
            values.append(value)
    return values


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _iso(value: datetime | None) -> str | None:
    value = _aware(value)
    return None if value is None else value.isoformat()


def _stable_key(*parts: Any) -> str:
    return hashlib.sha256("\0".join(str(part) for part in parts).encode()).hexdigest()


@SourceRegistry.register
class LodgeProjectAssetsSource(Source):
    """Read Lodge project asset inventory into workflow tables."""

    connector_type: ClassVar[str] = "lodge_project_assets"
    OUTPUT_KINDS: ClassVar[tuple[SourceOutputKind, ...]] = ("tables",)
    DEFAULT_ENTITY_MODEL = "latest_per_identity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        del config
        return ["Project asset inventory", "Project asset review items"]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._lookback_days = _bounded_int(
            config.get("lookback_days"),
            field_name="lookback_days",
            default=_DEFAULT_LOOKBACK_DAYS,
            minimum=1,
            maximum=_MAX_LOOKBACK_DAYS,
        )
        self._query_terms = _string_list(config.get("query_terms"), field_name="query_terms")
        self._include_documents = _parse_bool(
            config.get("include_documents"),
            field_name="include_documents",
            default=True,
        )
        self._include_files = _parse_bool(
            config.get("include_files"),
            field_name="include_files",
            default=True,
        )
        self._include_datatables = _parse_bool(
            config.get("include_datatables"),
            field_name="include_datatables",
            default=True,
        )
        self._include_agent_refs = _parse_bool(
            config.get("include_agent_asset_refs"),
            field_name="include_agent_asset_refs",
            default=True,
        )
        self._datatable_passthrough = _choice(
            config.get("datatable_passthrough"),
            field_name="datatable_passthrough",
            default="none",
            choices=_DATATABLE_PASSTHROUGH_MODES,
        )
        self._materialize_tables = _parse_bool(
            config.get("materialize_tables"),
            field_name="materialize_tables",
            default=True,
        )
        self._session_factory: Callable[[], Session] | None = None
        self._connector: ConnectorConfig | None = None
        self._tables: dict[str, list[dict[str, Any]]] = {
            "asset_inventory": [],
            "review_items": [],
        }

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
    ) -> None:
        self._session_factory = session_factory
        self._connector = connector

    def check_connection(self) -> tuple[bool, Optional[str]]:
        if self._lookback_days < 1:
            return False, "Lookback window must be positive."
        return True, None

    def streams(self) -> list[Stream]:
        return [LodgeProjectAssetsStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"lodge_project_assets:{stream.name}"

    async def preview_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
        streams: list[Stream],
    ) -> dict[str, Any]:
        del streams
        self.bind_runtime(session_factory=session_factory, connector=connector)
        rows = _collect_asset_tables(
            session_factory=session_factory,
            connector=connector,
            lookback_days=self._lookback_days,
            query_terms=self._query_terms,
            include_documents=self._include_documents,
            include_files=self._include_files,
            include_datatables=self._include_datatables,
            include_agent_refs=self._include_agent_refs,
        )
        return {
            "status": "ok",
            "records_found": len(rows["asset_inventory"]),
            "records_to_process": len(rows["asset_inventory"]),
            "records_to_skip": 0,
            "stream_count": 1,
            "stream_names": ["asset_inventory"],
            "tables": {key: len(value) for key, value in rows.items()},
            "records": rows["review_items"],
            "passthrough_datatables": _passthrough_datatables(
                rows["asset_inventory"],
                mode=self._datatable_passthrough,
            ),
            "preview_truncated": False,
        }

    def finalize_sync(
        self,
        *,
        session_factory: Callable[[], Session],
        connector: ConnectorConfig,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._materialize_tables:
            return {}
        table_specs = {
            "asset_inventory": ("Project asset inventory", ["asset_key"]),
            "review_items": ("Project asset review items", ["review_key"]),
        }
        out: dict[str, Any] = {"lodge_project_assets": {"tables": []}}
        for table_key, (display_name, key_columns) in table_specs.items():
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=self._tables.get(table_key) or [],
                display_name=display_name,
                source_path=f"lodge_project_assets:{table_key}",
                key_columns=key_columns,
            )
            if summary:
                out["lodge_project_assets"]["tables"].append(summary)
        passthrough = _passthrough_datatables(
            self._tables.get("asset_inventory") or [],
            mode=self._datatable_passthrough,
        )
        if passthrough:
            out["lodge_project_assets"]["passthrough_datatables"] = passthrough
        self._tables = {key: [] for key in self._tables}
        return out

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Lodge Project Assets",
            documentation_url=None,
            config_schema={
                "type": "object",
                "properties": {
                    "lookback_days": {
                        "type": "integer",
                        "default": _DEFAULT_LOOKBACK_DAYS,
                        "minimum": 1,
                        "maximum": _MAX_LOOKBACK_DAYS,
                        "title": "Lookback window",
                        "description": "Days of project asset history to inspect.",
                    },
                    "query_terms": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Terms to watch",
                        "description": (
                            "Optional words or phrases matched against asset names, "
                            "paths, and summaries."
                        ),
                    },
                    "include_documents": {"type": "boolean", "default": True},
                    "include_files": {"type": "boolean", "default": True},
                    "include_datatables": {"type": "boolean", "default": True},
                    "include_agent_asset_refs": {"type": "boolean", "default": True},
                    "datatable_passthrough": {
                        "type": "string",
                        "default": "none",
                        "enum": sorted(_DATATABLE_PASSTHROUGH_MODES),
                        "title": "Pass DataTables downstream",
                        "description": (
                            "Optionally expose matching DataTables as direct workflow outputs "
                            "so downstream steps can read their complete rows."
                        ),
                    },
                    "materialize_tables": {
                        "type": "boolean",
                        "default": True,
                        "title": "Materialize as DataTables",
                        "description": "Write inventory outputs as inspectable DataTables.",
                    },
                },
            },
            credentials_schema={"type": "object", "properties": {}},
            features={
                "supports_check_connection": True,
                "supports_incremental": True,
                "supports_streaming": True,
                "default_state_mode": "internal",
                "trigger_modes": ["stream", "manual"],
            },
            handler_categories=[],
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        if isinstance(exc, LodgeProjectAssetsConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )


class LodgeProjectAssetsStream(Stream):
    """Current project asset inventory rows."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: LodgeProjectAssetsSource) -> None:
        self._source = source
        self.name = "asset_inventory"  # type: ignore[misc]
        self.primary_key = "asset_key"  # type: ignore[misc]
        self.cursor_field = "updated_at"  # type: ignore[misc]
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        if self._source._session_factory is None or self._source._connector is None:
            raise LodgeProjectAssetsConfigError("Project assets source is not bound")
        rows = _collect_asset_tables(
            session_factory=self._source._session_factory,
            connector=self._source._connector,
            lookback_days=self._source._lookback_days,
            query_terms=self._source._query_terms,
            include_documents=self._source._include_documents,
            include_files=self._source._include_files,
            include_datatables=self._source._include_datatables,
            include_agent_refs=self._source._include_agent_refs,
        )
        self._source._tables = rows
        for row in rows["asset_inventory"]:
            yield StreamRecord(data=row)


def _collect_asset_tables(
    *,
    session_factory: Callable[[], Session],
    connector: ConnectorConfig,
    lookback_days: int,
    query_terms: list[str],
    include_documents: bool,
    include_files: bool,
    include_datatables: bool,
    include_agent_refs: bool,
) -> dict[str, list[dict[str, Any]]]:
    now = _utc_now()
    since = now - timedelta(days=lookback_days)
    rows: list[dict[str, Any]] = []
    with session_factory() as session:
        if include_documents:
            for document in session.exec(
                select(Document)
                .where(Document.project_id == connector.project_id)
                .where(Document.updated_at >= since)
                .order_by(col(Document.updated_at).desc())
            ).all():
                rows.append(
                    _asset_row(
                        asset_kind="document",
                        asset_id=str(document.id),
                        display_name=document.title,
                        source_path=document.source_path,
                        mime_type=document.mime_type,
                        row_count=None,
                        summary=None,
                        created_at=document.created_at,
                        updated_at=document.updated_at,
                        query_terms=query_terms,
                    )
                )
        if include_files:
            for file_asset in session.exec(
                select(FileAsset)
                .where(FileAsset.project_id == connector.project_id)
                .where(FileAsset.updated_at >= since)
                .order_by(col(FileAsset.updated_at).desc())
            ).all():
                rows.append(
                    _asset_row(
                        asset_kind="file",
                        asset_id=str(file_asset.id),
                        display_name=file_asset.name or file_asset.filename,
                        source_path=file_asset.filename,
                        mime_type=file_asset.content_type,
                        row_count=None,
                        summary=None,
                        created_at=file_asset.created_at,
                        updated_at=file_asset.updated_at,
                        query_terms=query_terms,
                    )
                )
        if include_datatables:
            for table in session.exec(
                select(DataTable)
                .where(DataTable.project_id == connector.project_id)
                .where(DataTable.updated_at >= since)
                .order_by(col(DataTable.updated_at).desc())
            ).all():
                rows.append(
                    _asset_row(
                        asset_kind="datatable",
                        asset_id=str(table.id),
                        display_name=table.display_name or table.source_filename,
                        source_path=table.source_path or table.source_filename,
                        mime_type="application/vnd.lodge.datatable",
                        row_count=table.row_count,
                        summary=None,
                        created_at=table.created_at,
                        updated_at=table.updated_at,
                        query_terms=query_terms,
                    )
                )
        if include_agent_refs:
            for ref in session.exec(
                select(AgentProjectAsset)
                .where(AgentProjectAsset.project_id == connector.project_id)
                .where(AgentProjectAsset.created_at >= since)
                .order_by(col(AgentProjectAsset.created_at).desc())
            ).all():
                rows.append(
                    _asset_row(
                        asset_kind=f"agent_ref:{ref.asset_kind}",
                        asset_id=str(ref.asset_id),
                        display_name=ref.display_name,
                        source_path=None,
                        mime_type=None,
                        row_count=None,
                        summary=ref.summary,
                        created_at=ref.created_at,
                        updated_at=ref.created_at,
                        query_terms=query_terms,
                    )
                )
    deduped = _dedupe_rows(rows)
    review_items = [
        _review_row(row, now=now)
        for row in deduped
        if row["matches_query"] or not query_terms
    ]
    return {
        "asset_inventory": deduped,
        "review_items": review_items,
    }


def _asset_row(
    *,
    asset_kind: str,
    asset_id: str,
    display_name: str | None,
    source_path: str | None,
    mime_type: str | None,
    row_count: int | None,
    summary: str | None,
    created_at: datetime | None,
    updated_at: datetime | None,
    query_terms: list[str],
) -> dict[str, Any]:
    searchable = " ".join(
        value
        for value in (display_name, source_path, summary, asset_kind)
        if isinstance(value, str)
    ).lower()
    matched_terms = [term for term in query_terms if term.lower() in searchable]
    return {
        "asset_key": f"{asset_kind}:{asset_id}",
        "asset_kind": asset_kind,
        "asset_id": asset_id,
        "display_name": display_name,
        "source_path": source_path,
        "mime_type": mime_type,
        "row_count": row_count,
        "summary": summary,
        "created_at": _iso(created_at),
        "updated_at": _iso(updated_at),
        "query_terms": query_terms,
        "matched_terms": matched_terms,
        "matches_query": bool(matched_terms) if query_terms else True,
    }


def _dedupe_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row["asset_key"])
        existing = by_key.get(key)
        if existing is None or str(row.get("updated_at") or "") > str(
            existing.get("updated_at") or ""
        ):
            by_key[key] = row
    return sorted(
        by_key.values(),
        key=lambda item: str(item.get("updated_at") or ""),
        reverse=True,
    )


def _review_row(row: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    detail = (
        "Asset matches the configured watch terms."
        if row["matched_terms"]
        else "Asset is within the configured lookback window."
    )
    return {
        "review_key": _stable_key(row["asset_key"], row.get("updated_at")),
        "severity": "info",
        "issue_type": "asset_candidate_for_processing",
        "subject": row.get("display_name") or row["asset_key"],
        "detail": detail,
        "asset_kind": row["asset_kind"],
        "asset_id": row["asset_id"],
        "matched_terms": row["matched_terms"],
        "observed_at": now.isoformat(),
    }


def _passthrough_datatables(
    asset_rows: list[dict[str, Any]],
    *,
    mode: str,
) -> list[dict[str, Any]]:
    if mode == "none":
        return []
    candidates = [
        row
        for row in asset_rows
        if row.get("asset_kind") == "datatable" and row.get("matches_query") is True
    ]
    if mode == "latest_matching":
        candidates = candidates[:1]
    elif mode == "largest_matching":
        candidates = sorted(
            candidates,
            key=lambda row: (
                int(row.get("row_count") or 0),
                str(row.get("updated_at") or ""),
            ),
            reverse=True,
        )[:1]
    elif mode != "all_matching":
        raise LodgeProjectAssetsConfigError(
            "config.datatable_passthrough must be one of: "
            + ", ".join(sorted(_DATATABLE_PASSTHROUGH_MODES))
        )
    return [
        {
            "id": row["asset_id"],
            "rows": row.get("row_count"),
            "display_name": (
                row.get("display_name")
                or row.get("source_path")
                or "Project DataTable"
            ),
            "source_path": row.get("source_path"),
            "mode": "passthrough",
        }
        for row in candidates
        if row.get("asset_id")
    ]


__all__ = ["LodgeProjectAssetsSource"]
