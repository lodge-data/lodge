"""Yahoo Finance ticker stream implementation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.yahoo_finance.config import (
    _DAILY_OR_WIDER_INTERVALS,
    _INTERVAL_SECONDS,
    _USER_AGENT,
    _YAHOO_CHART_URL,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.yahoo_finance.source import YahooFinanceSource


class YahooFinanceTickerStream(Stream):
    """One stream per ticker."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: YahooFinanceSource, ticker: str) -> None:
        self._source = source
        self._ticker = ticker
        self.name = (  # type: ignore[misc]
            ticker
            if source._interval in _DAILY_OR_WIDER_INTERVALS
            else f"{ticker}_{source._interval}"
        )
        if source._interval in _DAILY_OR_WIDER_INTERVALS:
            self.primary_key = ["ticker", "date"]  # type: ignore[misc]
            self.cursor_field = "date"  # type: ignore[misc]
        else:
            self.primary_key = ["ticker", "timestamp"]  # type: ignore[misc]
            self.cursor_field = "timestamp"  # type: ignore[misc]
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        last_seen_date: Optional[str] = (stream_state or {}).get("date")
        last_seen_ts: Optional[int] = (stream_state or {}).get("timestamp")
        interval = self._source._interval
        is_intraday = interval not in _DAILY_OR_WIDER_INTERVALS

        params: dict[str, Any] = {"interval": interval}
        if is_intraday and last_seen_ts is not None:
            buffer_seconds = max(_INTERVAL_SECONDS[interval], 60)
            params["period1"] = str(max(0, int(last_seen_ts) - buffer_seconds))
            params["period2"] = str(int(datetime.now(timezone.utc).timestamp()))
        elif last_seen_date:
            try:
                cutoff = datetime.fromisoformat(last_seen_date)
                params["period1"] = str(int(cutoff.timestamp()) - 86_400)
                params["period2"] = str(int(datetime.now(timezone.utc).timestamp()))
            except ValueError:
                params["range"] = self._source._range
        else:
            params["range"] = self._source._range

        materialize = self._source._materialize_tables
        if materialize:
            self._source._accumulator.setdefault(self.name, [])
            self._source._stream_meta[self.name] = {
                "primary_key": ["ticker", "timestamp"] if is_intraday else ["ticker", "date"],
                "cursor_field": "timestamp" if is_intraday else "date",
                "ticker": self._ticker,
                "interval": interval,
            }

        async with httpx.AsyncClient(timeout=20.0, headers={"User-Agent": _USER_AGENT}) as client:
            resp = await async_httpx_request_with_retries(
                client,
                "GET",
                _YAHOO_CHART_URL.format(ticker=self._ticker),
                params=params,
            )
            if resp.status_code == 404:
                self._source.skip_missing_ticker(self._ticker)
                return
            resp.raise_for_status()
            payload = resp.json()

        chart = payload.get("chart") or {}
        results = chart.get("result") or []
        if not results:
            return
        result = results[0]
        timestamps = result.get("timestamp") or []
        indicators = result.get("indicators") or {}
        quotes = (indicators.get("quote") or [{}])[0]
        opens = quotes.get("open") or []
        highs = quotes.get("high") or []
        lows = quotes.get("low") or []
        closes = quotes.get("close") or []
        volumes = quotes.get("volume") or []

        for i, ts in enumerate(timestamps):
            if ts is None:
                continue
            row_dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            row = {
                "ticker": self._ticker,
                "date": row_dt.date().isoformat(),
                "open": opens[i] if i < len(opens) else None,
                "high": highs[i] if i < len(highs) else None,
                "low": lows[i] if i < len(lows) else None,
                "close": closes[i] if i < len(closes) else None,
                "volume": volumes[i] if i < len(volumes) else None,
            }
            if is_intraday:
                row["timestamp"] = int(ts)
                row["datetime"] = row_dt.isoformat()
                row["interval"] = interval
            if materialize:
                self._source._accumulator[self.name].append(row)
            yield StreamRecord(data=row, file_info=None)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        if self._source._interval not in _DAILY_OR_WIDER_INTERVALS:
            ts = latest_record_data.get("timestamp")
            if ts is None:
                return dict(current_stream_state or {})
            return {"timestamp": int(ts)}
        date = latest_record_data.get("date")
        if not date:
            return dict(current_stream_state or {})
        return {"date": date}
