"""Hyperliquid public live market-data connector."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from typing import Any, ClassVar, Optional

import httpx
import websockets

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
    classify_http_status_error,
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec

logger = logging.getLogger(__name__)

_INFO_URL = "https://api.hyperliquid.xyz/info"
_WS_URL = "wss://api.hyperliquid.xyz/ws"
_USER_AGENT = "Mozilla/5.0 (compatible; LodgeConnectorBot/1.0; +https://lodgelabs.ai)"
_DEFAULT_SYMBOLS = ("BTC", "SOL", "HYPE")
_DEFAULT_CAPTURE_SECONDS = 30
_MIN_CAPTURE_SECONDS = 2
_MAX_CAPTURE_SECONDS = 300
_DEFAULT_MAX_RECORDS = 50_000
_MAX_RECORDS_LIMIT = 250_000


class HyperliquidMarketDataConfigError(ValueError):
    """Operator-supplied Hyperliquid config is invalid."""


def _normalize_symbols(raw: Any) -> list[str]:
    if raw is None:
        return list(_DEFAULT_SYMBOLS)
    if not isinstance(raw, list) or not raw:
        raise HyperliquidMarketDataConfigError(
            "Hyperliquid Market Data requires config.symbols to be a non-empty "
            "list of market symbols such as ['BTC', 'SOL', 'HYPE']."
        )
    symbols: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise HyperliquidMarketDataConfigError(
                f"config.symbols contains invalid entry: {item!r}"
            )
        symbol = item.strip().upper()
        if len(symbol) > 48 or any(char.isspace() for char in symbol):
            raise HyperliquidMarketDataConfigError(
                f"config.symbols entry {item!r} is not a valid Hyperliquid symbol"
            )
        if symbol not in symbols:
            symbols.append(symbol)
    return symbols


def _bounded_int(raw: Any, *, field_name: str, default: int, minimum: int, maximum: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise HyperliquidMarketDataConfigError(
            f"config.{field_name} must be an integer between {minimum} and {maximum}"
        )
    if raw < minimum or raw > maximum:
        raise HyperliquidMarketDataConfigError(
            f"config.{field_name} must be between {minimum} and {maximum}"
        )
    return raw


def _parse_bool(raw: Any, *, field_name: str, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise HyperliquidMarketDataConfigError(f"config.{field_name} must be a boolean")


@SourceRegistry.register
class HyperliquidMarketDataSource(Source):
    """Hyperliquid public all-mids WebSocket source."""

    connector_type: ClassVar[str] = "hyperliquid_market_data"
    OUTPUT_KINDS = ("tables",)
    DEFAULT_ENTITY_MODEL = "time_series"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        try:
            return _normalize_symbols(config.get("symbols"))
        except HyperliquidMarketDataConfigError:
            return None

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._symbols = _normalize_symbols(config.get("symbols"))
        self._dex = str(config.get("dex") or "")
        self._include_internal_symbols = _parse_bool(
            config.get("include_internal_symbols"),
            field_name="include_internal_symbols",
            default=False,
        )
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
        self._progress_reporter: Callable[[dict[str, Any]], None] | None = None
        self._stream_triggered = False

    def bind_runtime(
        self,
        *,
        session_factory: Callable[[], Any],
        connector: Any,
    ) -> None:
        self._session_factory = session_factory
        self._connector = connector

    def set_runtime_context(self, context: Optional[dict[str, Any]]) -> None:
        self._stream_triggered = bool(isinstance(context, dict) and context.get("stream_trigger"))

    def set_progress_reporter(self, reporter: Optional[Callable[[dict[str, Any]], None]]) -> None:
        self._progress_reporter = reporter

    def report_stream_progress(self, event: dict[str, Any]) -> None:
        if self._progress_reporter is None:
            return
        self._progress_reporter(
            {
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
        )

    def check_connection(self) -> tuple[bool, Optional[str]]:
        try:
            with httpx.Client(timeout=10.0, headers={"User-Agent": _USER_AGENT}) as client:
                response = httpx_request_with_retries(
                    client,
                    "POST",
                    _INFO_URL,
                    json={"type": "allMids", "dex": self._dex},
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    return False, "Unexpected Hyperliquid allMids response shape"
        except Exception as exc:
            error = classify_common_errors(exc)
            if error is not None:
                return False, error.message
            return False, truncate_error_message(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [HyperliquidAllMidsStream(source=self)]

    async def preview_sync(
        self,
        *,
        session_factory: Callable[[], Any],
        connector: Any,
        streams: list[Stream],
    ) -> dict[str, Any]:
        del session_factory, connector, streams
        payload = await _fetch_all_mids_snapshot(dex=self._dex)
        rows = _normalize_all_mids(
            {"channel": "allMids", "data": {"mids": payload}},
            symbols=self._symbols,
            include_internal_symbols=self._include_internal_symbols,
            received_at=datetime.now(timezone.utc),
        )
        return {
            "status": "ok",
            "connector_type": self.connector_type,
            "stream_name": "all_mids",
            "records_found": len(rows),
            "records_to_process": len(rows),
            "records_to_skip": 0,
            "records": rows,
            "preview_truncated": False,
        }

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"hyperliquid_market_data:{stream.name}"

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

        out: dict[str, Any] = {"hyperliquid_market_data": {"tables": []}}
        for stream_name, buffer in self._append_buffers.items():
            summary = buffer.summary()
            if summary:
                out["hyperliquid_market_data"]["tables"].append(summary)
        self._append_buffers.clear()

        for stream_name, records in self._accumulator.items():
            if not records:
                continue
            source_path = f"hyperliquid_market_data:{stream_name}"
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=records,
                display_name="Hyperliquid live mids",
                source_path=source_path,
                key_columns=["event_id"],
                write_mode="append",
            )
            if summary:
                out["hyperliquid_market_data"]["tables"].append(summary)
        self._accumulator.clear()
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
                display_name="Hyperliquid live mids",
                source_path=f"hyperliquid_market_data:{stream_name}",
                key_columns=["event_id"],
            )
            self._append_buffers[stream_name] = buffer
        buffer.append(row)

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Hyperliquid Market Data",
            documentation_url=(
                "https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/"
                "api/websocket/subscriptions"
            ),
            config_schema={
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": list(_DEFAULT_SYMBOLS),
                        "title": "Symbols",
                        "description": "Hyperliquid symbols to keep, for example BTC, SOL, HYPE.",
                    },
                    "dex": {
                        "type": "string",
                        "default": "",
                        "title": "Perp DEX",
                        "description": "Leave blank for the default Hyperliquid perp DEX.",
                    },
                    "capture_seconds": {
                        "type": "integer",
                        "default": _DEFAULT_CAPTURE_SECONDS,
                        "minimum": _MIN_CAPTURE_SECONDS,
                        "maximum": _MAX_CAPTURE_SECONDS,
                        "title": "Listen time",
                        "description": "How many seconds each live capture session listens.",
                    },
                    "max_records_per_sync": {
                        "type": "integer",
                        "default": _DEFAULT_MAX_RECORDS,
                        "minimum": 1,
                        "maximum": _MAX_RECORDS_LIMIT,
                        "title": "Record limit",
                        "description": "Stops each capture after this many normalized rows.",
                    },
                    "include_internal_symbols": {
                        "type": "boolean",
                        "default": False,
                        "title": "Include internal symbols",
                        "description": "Include @index keys in addition to named market symbols.",
                    },
                    "materialize_tables": {
                        "type": "boolean",
                        "default": True,
                        "title": "Save captured data as tables",
                    },
                },
            },
            credentials_schema={"type": "object", "properties": {}},
            features={
                "supports_check_connection": True,
                "supports_incremental": True,
                "default_state_mode": "internal",
                "trigger_modes": ["scheduled", "manual", "stream"],
                "supports_live_capture": True,
                "supports_streaming": True,
                "default_sync_interval_minutes": 5,
                "minimum_sync_interval_minutes": 5,
                "rate_limit_notes": (
                    "Uses one public allMids WebSocket subscription for all selected symbols."
                ),
            },
            handler_categories=[],
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, HyperliquidMarketDataConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
            )
        if isinstance(exc, httpx.HTTPStatusError):
            return classify_http_status_error(exc, status_400=ConnectorErrorKind.CONFIG_INVALID)
        if isinstance(exc, httpx.HTTPError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message=truncate_error_message(exc),
            )
        return ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN,
            message=truncate_error_message(exc),
        )


class HyperliquidAllMidsStream(Stream):
    """Bounded live capture of Hyperliquid allMids frames."""

    name: ClassVar[str] = "all_mids"
    primary_key: ClassVar[str] = "event_id"
    cursor_field: ClassVar[str] = "event_time_ms"
    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: HyperliquidMarketDataSource) -> None:
        self._source = source
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        last_event_time_ms = int((stream_state or {}).get("event_time_ms") or 0)
        rows_seen = 0
        last_progress_at = 0.0
        deadline = asyncio.get_running_loop().time() + self._source._capture_seconds
        subscription = {"type": "allMids", "dex": self._source._dex}
        self._source.report_stream_progress(
            {
                "message": "Opening Hyperliquid allMids WebSocket",
                "counts": {"rows_emitted": 0, "stream_name": self.name},
            }
        )
        async with websockets.connect(  # type: ignore[attr-defined]
            _WS_URL,
            additional_headers={"User-Agent": _USER_AGENT},
        ) as ws:
            await ws.send(json.dumps({"method": "subscribe", "subscription": subscription}))
            self._source.report_stream_progress(
                {
                    "message": "Subscribed to Hyperliquid allMids",
                    "counts": {"rows_emitted": 0, "stream_name": self.name},
                }
            )
            while rows_seen < self._source._max_records_per_sync:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                except asyncio.TimeoutError:
                    break
                if not isinstance(raw, str):
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    logger.warning("Hyperliquid emitted non-JSON message")
                    continue
                for row in _normalize_all_mids(
                    payload,
                    symbols=self._source._symbols,
                    include_internal_symbols=self._source._include_internal_symbols,
                    received_at=datetime.now(timezone.utc),
                ):
                    event_time_ms = int(row["event_time_ms"])
                    if last_event_time_ms and event_time_ms <= last_event_time_ms:
                        continue
                    self._source.buffer_live_row(self.name, row)
                    rows_seen += 1
                    now_monotonic = time.monotonic()
                    if rows_seen == 1 or now_monotonic - last_progress_at >= 2.0:
                        last_progress_at = now_monotonic
                        self._source.report_stream_progress(
                            {
                                "message": (
                                    f"Captured {rows_seen:,} live Hyperliquid mid row(s)"
                                ),
                                "current": rows_seen,
                                "counts": {"rows_emitted": rows_seen, "stream_name": self.name},
                            }
                        )
                    yield StreamRecord(data=row, file_info=None)
                    if rows_seen >= self._source._max_records_per_sync:
                        break
        self._source.report_stream_progress(
            {
                "message": f"Closed Hyperliquid capture after {rows_seen:,} row(s)",
                "current": rows_seen,
                "counts": {"rows_emitted": rows_seen, "stream_name": self.name},
            }
        )

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        current = dict(current_stream_state or {})
        event_time_ms = latest_record_data.get("event_time_ms")
        if event_time_ms is None:
            return current
        try:
            next_value = int(event_time_ms)
        except (TypeError, ValueError):
            return current
        if next_value > int(current.get("event_time_ms") or 0):
            current["event_time_ms"] = next_value
        return current


def _normalize_all_mids(
    payload: dict[str, Any],
    *,
    symbols: list[str],
    include_internal_symbols: bool,
    received_at: datetime,
) -> list[dict[str, Any]]:
    if payload.get("channel") != "allMids":
        return []
    data = payload.get("data")
    mids = data.get("mids") if isinstance(data, dict) else None
    if not isinstance(mids, dict):
        return []
    allowed = set(symbols)
    observed_at = received_at.isoformat()
    event_time_ms = int(received_at.timestamp() * 1000)
    rows: list[dict[str, Any]] = []
    for raw_symbol, raw_price in mids.items():
        symbol = str(raw_symbol).upper()
        if symbol.startswith("@") and not include_internal_symbols:
            continue
        if allowed and symbol not in allowed:
            continue
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price):
            continue
        rows.append(
            {
                "event_id": _event_id(symbol, observed_at, price),
                "symbol": symbol,
                "price": price,
                "currency": "usd",
                "source": "hyperliquid",
                "channel": "allMids",
                "observed_at": observed_at,
                "event_time_ms": event_time_ms,
            }
        )
    return rows


async def _fetch_all_mids_snapshot(*, dex: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": _USER_AGENT}) as client:
        response = await client.post(_INFO_URL, json={"type": "allMids", "dex": dex})
        response.raise_for_status()
        payload = response.json()
    if not isinstance(payload, dict):
        raise HyperliquidMarketDataConfigError(
            "Unexpected Hyperliquid allMids response shape"
        )
    return payload


def _event_id(symbol: str, observed_at: str, price: float) -> str:
    return hashlib.sha256(f"{symbol}:{observed_at}:{price:.12f}".encode("utf-8")).hexdigest()[:32]


__all__ = [
    "HyperliquidMarketDataConfigError",
    "HyperliquidMarketDataSource",
    "HyperliquidAllMidsStream",
]
