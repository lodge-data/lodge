"""Bounded Coinbase WebSocket stream capture."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import websockets

from backend.core.connectors.sources.base import (
    StateMode,
    Stream,
    StreamRecord,
    SyncMode,
)
from backend.core.connectors.sources.coinbase_market_data.config import _USER_AGENT, _WS_URL
from backend.core.connectors.sources.coinbase_market_data.normalize import (
    normalize_coinbase_message,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.coinbase_market_data.source import CoinbaseMarketDataSource

logger = logging.getLogger(__name__)


class CoinbaseMarketDataStream(Stream):
    """Bounded live WebSocket capture for one public Coinbase channel."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: CoinbaseMarketDataSource, channel: str) -> None:
        self._source = source
        self._channel = channel
        self.name = channel  # type: ignore[misc]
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

        subscribe = self._subscription_message()
        records_seen = 0
        last_progress_at = 0.0
        deadline = asyncio.get_running_loop().time() + self._source._capture_seconds

        self._source.report_stream_progress(
            {
                "message": f"Opening Coinbase WebSocket channel {self._channel}",
                "counts": {"rows_emitted": 0, "stream_name": self._channel},
            }
        )
        async with websockets.connect(  # type: ignore[attr-defined]
            _WS_URL,
            additional_headers={"User-Agent": _USER_AGENT},
        ) as ws:
            await ws.send(json.dumps(subscribe))
            self._source.report_stream_progress(
                {
                    "message": f"Subscribed to Coinbase {self._channel}",
                    "counts": {"rows_emitted": 0, "stream_name": self._channel},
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
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    logger.warning("Coinbase %s emitted non-JSON message", self._channel)
                    continue
                if not isinstance(payload, dict):
                    continue
                received_at = datetime.now(timezone.utc).isoformat()
                for row in normalize_coinbase_message(
                    payload,
                    expected_channel=self._channel,
                    received_at=received_at,
                ):
                    event_time_ms = int(row.get("event_time_ms") or 0)
                    if last_event_time_ms and event_time_ms <= last_event_time_ms:
                        continue
                    self._source.buffer_live_row(self._channel, row)
                    records_seen += 1
                    now_monotonic = time.monotonic()
                    if records_seen == 1 or now_monotonic - last_progress_at >= 2.0:
                        last_progress_at = now_monotonic
                        self._source.report_stream_progress(
                            {
                                "message": (
                                    f"Captured {records_seen:,} live Coinbase "
                                    f"{self._channel} row(s)"
                                ),
                                "current": records_seen,
                                "counts": {
                                    "rows_emitted": records_seen,
                                    "stream_name": self._channel,
                                },
                            }
                        )
                    yield StreamRecord(data=row, file_info=None)
                    if records_seen >= self._source._max_records_per_sync:
                        break
        self._source.report_stream_progress(
            {
                "message": (
                    f"Closed Coinbase {self._channel} capture after "
                    f"{records_seen:,} row(s)"
                ),
                "current": records_seen,
                "counts": {"rows_emitted": records_seen, "stream_name": self._channel},
            }
        )

    def _subscription_message(self) -> dict[str, Any]:
        message: dict[str, Any] = {
            "type": "subscribe",
            "channel": self._channel,
        }
        if self._channel != "heartbeats":
            message["product_ids"] = self._source._product_ids
        return message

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
