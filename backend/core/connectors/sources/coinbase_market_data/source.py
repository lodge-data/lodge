"""Source implementation for Coinbase public market data."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import Source, SourceOutputKind, Stream
from backend.core.connectors.sources.coinbase_market_data.config import (
    _DEFAULT_CAPTURE_SECONDS,
    _DEFAULT_MAX_RECORDS,
    _DEFAULT_STREAM_CAPTURE_SECONDS,
    _MAX_CAPTURE_SECONDS,
    _MAX_RECORDS_LIMIT,
    _MIN_CAPTURE_SECONDS,
    _REST_PRODUCT_URL,
    _USER_AGENT,
    CoinbaseMarketDataConfigError,
    _bounded_int,
    _normalize_channels,
    _normalize_products,
    _parse_bool,
)
from backend.core.connectors.sources.coinbase_market_data.spec import (
    coinbase_market_data_config_spec,
)
from backend.core.connectors.sources.coinbase_market_data.stream import (
    CoinbaseMarketDataStream,
)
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

logger = logging.getLogger(__name__)


@SourceRegistry.register
class CoinbaseMarketDataSource(Source):
    """Coinbase public live market-data source."""

    connector_type: ClassVar[str] = "coinbase_market_data"
    OUTPUT_KINDS = ("tables",)
    # Coinbase ticks: one row per (product_id, timestamp). Treat the
    # product_id as the canonical entity; price/volume become time-
    # series properties.
    DEFAULT_ENTITY_MODEL = "time_series"

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._config = dict(config)
        self._product_ids = _normalize_products(config.get("product_ids"))
        self._channels = _normalize_channels(config.get("channels"))
        self._capture_seconds = _bounded_int(
            config.get("capture_seconds"),
            field_name="capture_seconds",
            default=_DEFAULT_CAPTURE_SECONDS,
            minimum=_MIN_CAPTURE_SECONDS,
            maximum=_MAX_CAPTURE_SECONDS,
        )
        self._max_records_per_sync = _bounded_int(
            config.get("max_records_per_sync"),
            field_name="max_records_per_sync",
            default=_DEFAULT_MAX_RECORDS,
            minimum=1,
            maximum=_MAX_RECORDS_LIMIT,
        )
        self._materialize_tables = _parse_bool(
            config.get("materialize_tables"),
            field_name="materialize_tables",
            default=True,
        )
        self._accumulator: dict[str, list[dict[str, Any]]] = {}
        self._append_buffers: dict[str, Any] = {}
        self._session_factory: Callable[[], Any] | None = None
        self._connector: Any | None = None
        self._stream_triggered = False
        self._progress_reporter: Callable[[dict[str, Any]], None] | None = None

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], Any],
        connector: Any,
    ) -> None:
        self._session_factory = session_factory
        self._connector = connector

    def set_runtime_context(self, context: Optional[dict[str, Any]]) -> None:
        stream_triggered = bool(isinstance(context, dict) and context.get("stream_trigger"))
        self._stream_triggered = stream_triggered
        if not stream_triggered:
            return
        if "capture_seconds" not in self._config:
            self._capture_seconds = _DEFAULT_STREAM_CAPTURE_SECONDS
        if "max_records_per_sync" not in self._config:
            self._max_records_per_sync = _MAX_RECORDS_LIMIT

    def set_progress_reporter(
        self,
        reporter: Optional[Callable[[dict[str, Any]], None]],
    ) -> None:
        self._progress_reporter = reporter

    def report_stream_progress(self, event: dict[str, Any]) -> None:
        if self._progress_reporter is None:
            return
        payload = {
            "phase": "capturing_stream",
            "phase_label": "Capturing live stream",
            **event,
            "counts": {
                "stream_triggered": self._stream_triggered,
                "capture_seconds": self._capture_seconds,
                "max_records_per_sync": self._max_records_per_sync,
                **dict(event.get("counts") or {}),
            },
        }
        self._progress_reporter(payload)

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        materialize = _parse_bool(
            config.get("materialize_tables"),
            field_name="materialize_tables",
            default=True,
        )
        return ("tables",) if materialize else ("documents",)

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": _USER_AGENT}) as client:
                resp = httpx_request_with_retries(
                    client,
                    "GET",
                    _REST_PRODUCT_URL.format(product_id=self._product_ids[0]),
                )
                resp.raise_for_status()
        except Exception as exc:
            error = classify_common_errors(exc)
            if error is not None:
                return False, error.message
            return False, truncate_error_message(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [
            CoinbaseMarketDataStream(source=self, channel=channel) for channel in self._channels
        ]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"coinbase_market_data:{stream.name}"

    def finalize_sync(
        self,
        *,
        session_factory: Any,
        connector: Any,
        processed_document_ids: list[Any],
    ) -> dict[str, Any]:
        del processed_document_ids
        if not self._materialize_tables:
            return {}

        from backend.core.connectors.sources.tabular_sync import commit_tabular_table

        out: dict[str, Any] = {"coinbase_market_data": {"tables": []}}
        for stream_name, buffer in self._append_buffers.items():
            summary = buffer.summary()
            if summary:
                summary["channel"] = stream_name
                out["coinbase_market_data"]["tables"].append(summary)
        self._append_buffers.clear()

        for stream_name, records in self._accumulator.items():
            if not records:
                continue
            source_path = f"coinbase_market_data:{stream_name}"
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=records,
                display_name=f"Coinbase {stream_name}",
                source_path=source_path,
                key_columns=["event_id"],
                write_mode="append",
            )
            if summary:
                summary["channel"] = stream_name
                out["coinbase_market_data"]["tables"].append(summary)

        self._accumulator.clear()
        logger.info(
            "Coinbase finalize_sync: connector=%s materialized %d tables",
            connector.id,
            len(out["coinbase_market_data"]["tables"]),
        )
        return out

    def buffer_live_row(self, stream_name: str, row: dict[str, Any]) -> None:
        if not self._materialize_tables:
            return
        if self._session_factory is None or self._connector is None:
            self._accumulator.setdefault(stream_name, []).append(row)
            return
        buffer = self._append_buffers.get(stream_name)
        if buffer is None:
            from backend.core.connectors.sources.tabular_sync import TabularAppendBuffer

            buffer = TabularAppendBuffer(
                session_factory=self._session_factory,
                connector=self._connector,
                display_name=f"Coinbase {stream_name}",
                source_path=f"coinbase_market_data:{stream_name}",
                key_columns=["event_id"],
            )
            self._append_buffers[stream_name] = buffer
        buffer.append(row)

    @classmethod
    def spec(cls) -> ConfigSpec:
        return coinbase_market_data_config_spec(cls.connector_type)

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, CoinbaseMarketDataConfigError):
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
