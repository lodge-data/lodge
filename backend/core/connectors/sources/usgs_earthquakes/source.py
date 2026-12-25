"""Source implementation for USGS earthquake summary feeds."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    classify_common_errors,
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.usgs_earthquakes.config import (
    _USER_AGENT,
    _USGS_BASE,
    UsgsEarthquakesConfigError,
    _normalize_feed,
)
from backend.core.connectors.sources.usgs_earthquakes.spec import build_usgs_earthquakes_spec
from backend.core.connectors.sources.usgs_earthquakes.stream import UsgsEarthquakesStream

logger = logging.getLogger(__name__)


@SourceRegistry.register
class UsgsEarthquakesSource(Source):
    """USGS earthquake feed -- public, no auth."""

    connector_type: ClassVar[str] = "usgs_earthquakes"
    OUTPUT_KINDS = ("tables",)
    SCOPE_FIELDS: ClassVar[list[str]] = ["feed"]
    DEFAULT_ENTITY_MODEL = "row_per_entity"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        try:
            feed = _normalize_feed(config.get("feed"))
        except UsgsEarthquakesConfigError:
            return None
        return [f"earthquakes_{feed}"]

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._feed: str = _normalize_feed(config.get("feed"))
        self._include_geometry: bool = bool(config.get("include_derived_geometry", True))
        self._materialize_tables: bool = bool(config.get("materialize_tables", True))
        self._accumulator: dict[str, list[dict[str, Any]]] = {}
        self._stream_meta: dict[str, dict[str, Any]] = {}

    def check_connection(self) -> tuple[bool, Optional[str]]:
        url = f"{_USGS_BASE}/{self._feed}.csv"
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": _USER_AGENT}) as client:
                resp = httpx_request_with_retries(client, "HEAD", url, follow_redirects=True)
                resp.raise_for_status()
        except Exception as exc:
            error = classify_common_errors(exc)
            if error is not None:
                return False, error.message
            return False, truncate_error_message(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [UsgsEarthquakesStream(source=self, feed=self._feed)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"usgs_earthquakes:{stream.name}"

    def finalize_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._materialize_tables or not self._accumulator:
            return {}

        import pandas as pd
        from sqlmodel import col, select

        from backend.core.tables.ingestion.core import (
            build_schema_snapshot,
            create_table_from_dataframe,
        )
        from backend.core.tables.transactions import commit_upsert
        from backend.models.tables.data_tables import DataTable

        out: dict[str, Any] = {"usgs_earthquakes": {"tables": []}}
        for stream_name, records in self._accumulator.items():
            if not records:
                continue
            df = pd.DataFrame(records)
            meta = self._stream_meta.get(stream_name) or {}
            primary_key = meta.get("primary_key") or "id"
            key_columns = [primary_key] if isinstance(primary_key, str) else list(primary_key)
            source_path = f"usgs_earthquakes:{stream_name}"

            with session_factory() as session:
                existing = session.scalars(
                    select(DataTable).where(
                        DataTable.connector_config_id == connector.id,
                        DataTable.source_path == source_path,
                        col(DataTable.archived_at).is_(None),
                    )
                ).first()
                schema_snapshot = build_schema_snapshot(df)

                if existing is None or existing.live_transaction_id is None:
                    table = create_table_from_dataframe(
                        session=session,
                        project_id=connector.project_id,
                        display_name=stream_name,
                        df=df,
                        source_filename=source_path,
                        connector_config_id=connector.id,
                        source_path=source_path,
                    )
                    if table.pk_columns is None:
                        table.pk_columns = key_columns
                        session.add(table)
                    session.commit()
                    out["usgs_earthquakes"]["tables"].append(
                        {
                            "feed": stream_name,
                            "id": str(table.id),
                            "rows": len(df),
                            "mode": "snapshot",
                        }
                    )
                else:
                    idempotency_key = (
                        f"sync:{connector.id}:{stream_name}:"
                        f"{datetime.now(timezone.utc).isoformat()}"
                    )
                    commit_upsert(
                        session,
                        datatable_id=existing.id,
                        df=df,
                        schema_snapshot=schema_snapshot,
                        key_columns=key_columns,
                        idempotency_key=idempotency_key,
                        message=f"usgs_earthquakes sync stream={stream_name}",
                    )
                    session.commit()
                    out["usgs_earthquakes"]["tables"].append(
                        {
                            "feed": stream_name,
                            "id": str(existing.id),
                            "rows": len(df),
                            "mode": "upsert",
                        }
                    )

        self._accumulator.clear()
        self._stream_meta.clear()
        logger.info(
            "USGS earthquakes finalize_sync: connector=%s materialized %d tables",
            connector.id,
            len(out["usgs_earthquakes"]["tables"]),
        )
        return out

    @classmethod
    def spec(cls) -> ConfigSpec:
        return build_usgs_earthquakes_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, UsgsEarthquakesConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(
                exc,
                status_400=ConnectorErrorKind.CONFIG_INVALID,
                status_404=ConnectorErrorKind.CONFIG_INVALID,
            )
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )
