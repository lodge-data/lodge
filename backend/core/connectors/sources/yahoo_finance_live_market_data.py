"""Yahoo Finance public live market-data connector."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import math
import struct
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
    truncate_error_message,
)
from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.spec import ConfigSpec

logger = logging.getLogger(__name__)

_QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"
_CHART_URL_TEMPLATE = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_WS_URL = "wss://streamer.finance.yahoo.com/"
_USER_AGENT = "Mozilla/5.0 (compatible; LodgeConnectorBot/1.0; +https://lodgelabs.ai)"
_DEFAULT_CAPTURE_SECONDS = 30
_MIN_CAPTURE_SECONDS = 2
_MAX_CAPTURE_SECONDS = 300
_DEFAULT_MAX_RECORDS = 50_000
_MAX_RECORDS_LIMIT = 250_000


class YahooFinanceLiveMarketDataConfigError(ValueError):
    """Operator-supplied Yahoo live market-data config is invalid."""


def _normalize_symbols(raw: Any) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise YahooFinanceLiveMarketDataConfigError(
            "Yahoo Finance live market data requires config.symbols to be a "
            "non-empty list of ticker symbols such as ['PLTR', 'LLY', 'NVO']."
        )
    symbols: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise YahooFinanceLiveMarketDataConfigError(
                f"config.symbols contains invalid entry: {item!r}"
            )
        symbol = item.strip().upper()
        if len(symbol) > 24 or any(char.isspace() for char in symbol):
            raise YahooFinanceLiveMarketDataConfigError(
                f"config.symbols entry {item!r} is not a valid ticker symbol"
            )
        if symbol not in symbols:
            symbols.append(symbol)
    return symbols


def _bounded_int(raw: Any, *, field_name: str, default: int, minimum: int, maximum: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise YahooFinanceLiveMarketDataConfigError(
            f"config.{field_name} must be an integer between {minimum} and {maximum}"
        )
    if raw < minimum or raw > maximum:
        raise YahooFinanceLiveMarketDataConfigError(
            f"config.{field_name} must be between {minimum} and {maximum}"
        )
    return raw


def _parse_bool(raw: Any, *, field_name: str, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise YahooFinanceLiveMarketDataConfigError(f"config.{field_name} must be a boolean")


def _read_varint(data: bytes, offset: int) -> tuple[int, int]:
    shift = 0
    value = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
        if shift > 70:
            break
    raise YahooFinanceLiveMarketDataConfigError("Malformed Yahoo streamer protobuf frame")


def _zigzag_decode(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


def _finite_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _decode_pricing_frame(raw_message: str) -> dict[str, Any]:
    data = base64.b64decode(raw_message)
    offset = 0
    parsed: dict[str, Any] = {}
    while offset < len(data):
        key, offset = _read_varint(data, offset)
        field_number = key >> 3
        wire_type = key & 0x07
        if wire_type == 0:
            value, offset = _read_varint(data, offset)
            if field_number in {3, 9, 14, 19, 21, 22, 24, 26}:
                value = _zigzag_decode(value)
            parsed[str(field_number)] = value
        elif wire_type == 1:
            parsed[str(field_number)] = struct.unpack("<d", data[offset : offset + 8])[0]
            offset += 8
        elif wire_type == 2:
            length, offset = _read_varint(data, offset)
            payload = data[offset : offset + length]
            offset += length
            parsed[str(field_number)] = payload.decode("utf-8", errors="replace")
        elif wire_type == 5:
            parsed[str(field_number)] = struct.unpack("<f", data[offset : offset + 4])[0]
            offset += 4
        else:
            raise YahooFinanceLiveMarketDataConfigError(
                f"Unsupported Yahoo streamer protobuf wire type {wire_type}"
            )
    return parsed


def _frame_to_row(raw_message: str, *, received_at: str) -> dict[str, Any] | None:
    frame = _decode_pricing_frame(raw_message)
    symbol = str(frame.get("1") or "").strip().upper()
    price = _finite_float(frame.get("2"))
    event_time_ms = frame.get("3")
    if not symbol or price is None or event_time_ms is None:
        return None
    try:
        event_ms = int(event_time_ms)
    except (TypeError, ValueError):
        return None
    source_timestamp = datetime.fromtimestamp(event_ms / 1000, tz=timezone.utc).isoformat()
    event_id = hashlib.sha256(f"yahoo-live:{symbol}:{event_ms}:{price}".encode()).hexdigest()
    return {
        "event_id": event_id,
        "symbol": symbol,
        "price": price,
        "currency": _optional_string(frame.get("4")),
        "exchange": _optional_string(frame.get("5")),
        "quote_type": _optional_string(frame.get("6")),
        "market_hours": _optional_string(frame.get("7")),
        "change_percent": _finite_float(frame.get("8")),
        "day_volume": _optional_int(frame.get("9")),
        "day_high": _finite_float(frame.get("10")),
        "day_low": _finite_float(frame.get("11")),
        "change": _finite_float(frame.get("12")),
        "short_name": _optional_string(frame.get("13")),
        "open_price": _finite_float(frame.get("15")),
        "previous_close": _finite_float(frame.get("16")),
        "bid": _finite_float(frame.get("23")),
        "bid_size": _optional_int(frame.get("24")),
        "ask": _finite_float(frame.get("25")),
        "ask_size": _optional_int(frame.get("26")),
        "price_hint": _optional_int(frame.get("27")),
        "source": "yahoo_finance_live",
        "channel": "streamer",
        "observed_at": received_at,
        "event_time_ms": event_ms,
        "event_time": source_timestamp,
    }


def _last_finite(values: list[Any]) -> float | None:
    for value in reversed(values):
        parsed = _finite_float(value)
        if parsed is not None:
            return parsed
    return None


def _chart_payload_to_row(
    symbol: str,
    payload: dict[str, Any],
    *,
    received_at: str,
) -> dict[str, Any] | None:
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        return None
    results = chart.get("result")
    if not isinstance(results, list) or not results:
        return None
    result = results[0]
    if not isinstance(result, dict):
        return None
    meta = result.get("meta")
    if not isinstance(meta, dict):
        meta = {}
    timestamps = result.get("timestamp")
    indicators = result.get("indicators")
    quotes: list[dict[str, Any]] = []
    if isinstance(indicators, dict) and isinstance(indicators.get("quote"), list):
        quotes = [item for item in indicators["quote"] if isinstance(item, dict)]

    price = _finite_float(meta.get("regularMarketPrice"))
    event_time_seconds = meta.get("regularMarketTime")
    if price is None and quotes:
        price = _last_finite(list(quotes[0].get("close") or []))
    if event_time_seconds is None and isinstance(timestamps, list) and timestamps:
        event_time_seconds = timestamps[-1]
    if price is None or event_time_seconds is None:
        return None
    try:
        event_ms = int(float(event_time_seconds) * 1000)
    except (TypeError, ValueError):
        return None
    normalized_symbol = str(meta.get("symbol") or symbol).strip().upper()
    if not normalized_symbol:
        return None
    previous_close = _finite_float(meta.get("previousClose") or meta.get("chartPreviousClose"))
    if previous_close is None or previous_close == 0:
        change = None
        change_percent = None
    else:
        change = price - previous_close
        change_percent = (change / previous_close) * 100
    event_id = hashlib.sha256(
        f"yahoo-chart:{normalized_symbol}:{event_ms}:{price}".encode()
    ).hexdigest()
    return {
        "event_id": event_id,
        "symbol": normalized_symbol,
        "price": price,
        "currency": _optional_string(meta.get("currency")),
        "exchange": _optional_string(meta.get("exchangeName")),
        "quote_type": _optional_string(meta.get("instrumentType")),
        "market_hours": None,
        "change_percent": change_percent,
        "day_volume": _optional_int(meta.get("regularMarketVolume")),
        "day_high": _finite_float(meta.get("regularMarketDayHigh")),
        "day_low": _finite_float(meta.get("regularMarketDayLow")),
        "change": change,
        "short_name": _optional_string(meta.get("shortName")),
        "open_price": _finite_float(meta.get("regularMarketOpen")),
        "previous_close": previous_close,
        "bid": None,
        "bid_size": None,
        "ask": None,
        "ask_size": None,
        "price_hint": _optional_int(meta.get("priceHint")),
        "source": "yahoo_finance_chart",
        "channel": "chart_snapshot",
        "observed_at": received_at,
        "event_time_ms": event_ms,
        "event_time": datetime.fromtimestamp(event_ms / 1000, tz=timezone.utc).isoformat(),
    }


async def _fetch_chart_fallback_rows(
    symbols: list[str],
    *,
    received_at: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": _USER_AGENT}) as client:
        for symbol in symbols:
            try:
                response = await client.get(
                    _CHART_URL_TEMPLATE.format(symbol=symbol),
                    params={"range": "1d", "interval": "1m", "includePrePost": "true"},
                )
                response.raise_for_status()
                payload = response.json()
            except Exception:
                logger.warning("Yahoo Finance chart fallback failed for symbol=%s", symbol)
                continue
            row = _chart_payload_to_row(symbol, payload, received_at=received_at)
            if row is not None:
                rows.append(row)
    return rows


@SourceRegistry.register
class YahooFinanceLiveMarketDataSource(Source):
    """Yahoo Finance public WebSocket source for live quote updates."""

    connector_type: ClassVar[str] = "yahoo_finance_live_market_data"
    OUTPUT_KINDS = ("tables",)
    DEFAULT_ENTITY_MODEL = "time_series"

    @classmethod
    def predict_table_names(cls, config: dict[str, Any]) -> Optional[list[str]]:
        try:
            symbols = ", ".join(_normalize_symbols(config.get("symbols")))
            return [f"Yahoo Finance live quotes: {symbols}"]
        except YahooFinanceLiveMarketDataConfigError:
            return None

    @classmethod
    def preview_output_kinds(cls, config: dict[str, Any]) -> tuple[SourceOutputKind, ...]:
        return ("tables",) if bool(config.get("materialize_tables", True)) else ("documents",)

    def __init__(self, credentials: dict[str, Any], config: dict[str, Any]) -> None:
        super().__init__(credentials, config)
        self._symbols = _normalize_symbols(config.get("symbols"))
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
                    "GET",
                    _QUOTE_URL,
                    params={"symbols": ",".join(self._symbols[:10])},
                )
                response.raise_for_status()
                payload = response.json()
                quote_response = payload.get("quoteResponse") if isinstance(payload, dict) else None
                if not isinstance(quote_response, dict):
                    return False, "Unexpected Yahoo quote response shape"
        except Exception as exc:
            error = classify_common_errors(exc)
            if error is not None:
                return False, error.message
            return False, truncate_error_message(exc)
        return True, None

    def streams(self) -> list[Stream]:
        return [YahooFinanceLiveQuoteStream(source=self)]

    def materialized_source_path(self, stream: Stream) -> Optional[str]:
        if not self._materialize_tables:
            return None
        return f"yahoo_finance_live_market_data:{stream.name}"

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

        from sqlmodel import col, select

        from backend.core.connectors.sources.tabular_sync import commit_tabular_table
        from backend.models.tables.data_tables import DataTable

        out: dict[str, Any] = {"yahoo_finance_live_market_data": {"tables": []}}
        flushed_stream_names = set(self._append_buffers)
        for stream_name, buffer in self._append_buffers.items():
            summary = buffer.summary()
            if summary:
                out["yahoo_finance_live_market_data"]["tables"].append(summary)
        self._append_buffers.clear()

        stream_names = (set(self._accumulator) | {"live_quotes"}) - flushed_stream_names
        for stream_name in sorted(stream_names):
            records = self._accumulator.get(stream_name) or []
            source_path = f"yahoo_finance_live_market_data:{stream_name}"
            if not records:
                with session_factory() as session:
                    existing = session.scalars(
                        select(DataTable).where(
                            DataTable.connector_config_id == connector.id,
                            DataTable.source_path == source_path,
                            col(DataTable.archived_at).is_(None),
                        )
                    ).first()
                    if existing is not None:
                        out["yahoo_finance_live_market_data"]["tables"].append(
                            {"id": str(existing.id), "rows": 0, "mode": "no_change"}
                        )
                continue
            display_name = "Yahoo Finance live quotes"
            summary = commit_tabular_table(
                session_factory=session_factory,
                connector=connector,
                rows=records,
                display_name=display_name,
                source_path=source_path,
                key_columns=["event_id"],
                write_mode="append",
            )
            if summary:
                out["yahoo_finance_live_market_data"]["tables"].append(summary)

        self._accumulator.clear()
        logger.info(
            "Yahoo Finance live finalize_sync: connector=%s materialized %d tables",
            connector.id,
            len(out["yahoo_finance_live_market_data"]["tables"]),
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
                display_name="Yahoo Finance live quotes",
                source_path=f"yahoo_finance_live_market_data:{stream_name}",
                key_columns=["event_id"],
            )
            self._append_buffers[stream_name] = buffer
        buffer.append(row)

    @classmethod
    def spec(cls) -> ConfigSpec:
        return ConfigSpec(
            connector_type=cls.connector_type,
            display_name="Yahoo Finance Live Market Data",
            documentation_url="https://query1.finance.yahoo.com/v7/finance/quote?symbols=PLTR",
            config_schema={
                "type": "object",
                "required": ["symbols"],
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "title": "Symbols",
                        "description": (
                            "Ticker symbols to subscribe to, for example AAPL, "
                            "MSFT, or BRK.B."
                        ),
                    },
                    "capture_seconds": {
                        "type": "integer",
                        "default": _DEFAULT_CAPTURE_SECONDS,
                        "minimum": _MIN_CAPTURE_SECONDS,
                        "maximum": _MAX_CAPTURE_SECONDS,
                        "title": "Capture window",
                        "description": "Seconds of WebSocket ticks to capture per stream run.",
                    },
                    "max_records_per_sync": {
                        "type": "integer",
                        "default": _DEFAULT_MAX_RECORDS,
                        "minimum": 1,
                        "maximum": _MAX_RECORDS_LIMIT,
                        "title": "Max records per run",
                        "description": "Hard cap on decoded quote rows captured per run.",
                    },
                    "materialize_tables": {
                        "type": "boolean",
                        "default": True,
                        "title": "Materialize as DataTables",
                        "description": "When on, live quote events land as DataTable rows.",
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
                "default_sync_interval_minutes": None,
                "minimum_sync_interval_minutes": None,
                "stream_transport": "websocket",
                "rate_limit_notes": (
                    "Uses Yahoo's public WebSocket quote streamer and captures bounded "
                    "durable batches when stream triggers fire."
                ),
            },
            handler_categories=[],
        )

    @staticmethod
    def categorize_error(exc: BaseException) -> ConnectorError:
        common = classify_common_errors(exc)
        if common is not None:
            return common
        if isinstance(exc, YahooFinanceLiveMarketDataConfigError):
            return ConnectorError.from_kind(
                ConnectorErrorKind.CONFIG_INVALID,
                message=truncate_error_message(exc),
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


class YahooFinanceLiveQuoteStream(Stream):
    """Bounded live WebSocket quote capture for one symbol set."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: YahooFinanceLiveMarketDataSource) -> None:
        self._source = source
        self.name = "live_quotes"  # type: ignore[misc]
        self.primary_key = "event_id"  # type: ignore[misc]
        self.cursor_field = "event_time_ms"  # type: ignore[misc]
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        last_event_time_ms = int((stream_state or {}).get("event_time_ms") or 0)
        records_seen = 0
        symbols_seen: set[str] = set()
        last_progress_at = 0.0
        deadline = asyncio.get_running_loop().time() + self._source._capture_seconds
        self._source.report_stream_progress(
            {
                "message": "Opening Yahoo Finance live quote stream",
                "counts": {"rows_emitted": 0, "stream_name": self.name},
            }
        )
        async with websockets.connect(  # type: ignore[attr-defined]
            _WS_URL,
            additional_headers={"User-Agent": _USER_AGENT},
        ) as ws:
            await ws.send(json.dumps({"subscribe": self._source._symbols}))
            self._source.report_stream_progress(
                {
                    "message": (
                        "Subscribed to Yahoo Finance live quotes for "
                        + ", ".join(self._source._symbols)
                    ),
                    "counts": {"rows_emitted": 0, "stream_name": self.name},
                }
            )
            while records_seen < self._source._max_records_per_sync:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                except asyncio.TimeoutError:
                    break
                if not isinstance(raw, str):
                    continue
                received_at = datetime.now(timezone.utc).isoformat()
                try:
                    row = _frame_to_row(raw, received_at=received_at)
                except Exception:
                    logger.warning("Yahoo Finance live stream emitted undecodable frame")
                    continue
                if row is None:
                    continue
                event_time_ms = int(row.get("event_time_ms") or 0)
                if last_event_time_ms and event_time_ms <= last_event_time_ms:
                    continue
                self._source.buffer_live_row(self.name, row)
                symbols_seen.add(str(row.get("symbol") or "").upper())
                records_seen += 1
                now_monotonic = time.monotonic()
                if records_seen == 1 or now_monotonic - last_progress_at >= 2.0:
                    last_progress_at = now_monotonic
                    self._source.report_stream_progress(
                        {
                            "message": (
                                f"Captured {records_seen:,} live Yahoo Finance "
                                "quote row(s)"
                            ),
                            "current": records_seen,
                            "counts": {
                                "rows_emitted": records_seen,
                                "stream_name": self.name,
                            },
                        }
                    )
                yield StreamRecord(data=row, file_info=None)
        missing_symbols = [
            symbol for symbol in self._source._symbols if symbol not in symbols_seen
        ]
        if missing_symbols and records_seen < self._source._max_records_per_sync:
            received_at = datetime.now(timezone.utc).isoformat()
            fallback_rows = await _fetch_chart_fallback_rows(
                missing_symbols,
                received_at=received_at,
            )
            for row in fallback_rows:
                if records_seen >= self._source._max_records_per_sync:
                    break
                self._source.buffer_live_row(self.name, row)
                records_seen += 1
                self._source.report_stream_progress(
                    {
                        "message": (
                            "Captured Yahoo Finance chart snapshot for "
                            f"{row.get('symbol')}"
                        ),
                        "current": records_seen,
                        "counts": {
                            "rows_emitted": records_seen,
                            "stream_name": self.name,
                            "fallback_rows": len(fallback_rows),
                        },
                    }
                )
                yield StreamRecord(data=row, file_info=None)
        self._source.report_stream_progress(
            {
                "message": (
                    f"Closed Yahoo Finance live quote capture after "
                    f"{records_seen:,} row(s)"
                ),
                "current": records_seen,
                "counts": {"rows_emitted": records_seen, "stream_name": self.name},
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
