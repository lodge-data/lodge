"""Coinbase WebSocket payload normalization."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

from backend.core.connectors.sources.coinbase_market_data.config import _SUPPORTED_CHANNELS


def _iso_to_ms(raw: Any) -> int:
    if not isinstance(raw, str) or not raw:
        return 0
    text = raw.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _safe_float(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _event_id(parts: list[Any]) -> str:
    raw = _stable_json(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _base_row(
    *,
    channel: str,
    payload: dict[str, Any],
    event: dict[str, Any] | None,
    item: dict[str, Any],
    received_at: str,
) -> dict[str, Any]:
    message_time = payload.get("timestamp")
    item_time = item.get("time") or item.get("event_time") or item.get("timestamp")
    event_time = item_time if isinstance(item_time, str) and item_time else message_time
    if not isinstance(event_time, str):
        event_time = received_at
    event_type = event.get("type") if event else payload.get("type")
    product_id = item.get("product_id") or payload.get("product_id")
    sequence_num = payload.get("sequence_num") or payload.get("sequence")
    trade_id = item.get("trade_id") or payload.get("trade_id")
    event_time_ms = _iso_to_ms(event_time)
    row = {
        "event_id": "",
        "channel": channel,
        "event_type": event_type,
        "product_id": product_id,
        "sequence_num": sequence_num,
        "trade_id": str(trade_id) if trade_id is not None else None,
        "event_time": event_time,
        "event_time_ms": event_time_ms,
        "received_at": received_at,
        "raw_event": _stable_json(item if item else payload),
    }
    row["event_id"] = _event_id(
        [
            channel,
            product_id,
            trade_id,
            sequence_num,
            event_time,
            item,
        ]
    )
    return row


def _ticker_row(
    *,
    channel: str,
    payload: dict[str, Any],
    event: dict[str, Any] | None,
    ticker: dict[str, Any],
    received_at: str,
) -> dict[str, Any]:
    row = _base_row(
        channel=channel,
        payload=payload,
        event=event,
        item=ticker,
        received_at=received_at,
    )
    row.update(
        {
            "price": _safe_float(ticker.get("price") or payload.get("price")),
            "best_bid": _safe_float(ticker.get("best_bid") or payload.get("best_bid")),
            "best_ask": _safe_float(ticker.get("best_ask") or payload.get("best_ask")),
            "last_size": _safe_float(ticker.get("last_size") or payload.get("last_size")),
            "volume_24h": _safe_float(
                ticker.get("volume_24_h") or ticker.get("volume_24h") or payload.get("volume_24h")
            ),
        }
    )
    return row


def _trade_row(
    *,
    channel: str,
    payload: dict[str, Any],
    event: dict[str, Any] | None,
    trade: dict[str, Any],
    received_at: str,
) -> dict[str, Any]:
    row = _base_row(
        channel=channel,
        payload=payload,
        event=event,
        item=trade,
        received_at=received_at,
    )
    row.update(
        {
            "price": _safe_float(trade.get("price") or payload.get("price")),
            "size": _safe_float(
                trade.get("size")
                or trade.get("last_size")
                or trade.get("qty")
                or payload.get("last_size")
            ),
            "side": trade.get("side") or payload.get("side"),
        }
    )
    return row


def _heartbeat_row(
    *,
    channel: str,
    payload: dict[str, Any],
    event: dict[str, Any] | None,
    heartbeat: dict[str, Any],
    received_at: str,
) -> dict[str, Any]:
    row = _base_row(
        channel=channel,
        payload=payload,
        event=event,
        item=heartbeat,
        received_at=received_at,
    )
    counter = heartbeat.get("heartbeat_counter") or payload.get("heartbeat_counter")
    row.update(
        {
            "heartbeat_counter": str(counter) if counter is not None else None,
            "current_time": heartbeat.get("current_time") or payload.get("current_time"),
        }
    )
    if row["event_time_ms"] == 0:
        row["event_time_ms"] = _iso_to_ms(row.get("current_time"))
    row["event_id"] = _event_id(
        [
            channel,
            row.get("sequence_num"),
            row.get("heartbeat_counter"),
            row.get("current_time"),
        ]
    )
    return row


def normalize_coinbase_message(
    payload: dict[str, Any],
    *,
    expected_channel: str,
    received_at: str,
) -> list[dict[str, Any]]:
    """Normalize Coinbase Advanced or Exchange-style WebSocket messages."""
    channel = str(payload.get("channel") or payload.get("type") or expected_channel)
    if channel == "subscriptions" or payload.get("type") in {"subscriptions", "error"}:
        return []
    if channel not in _SUPPORTED_CHANNELS:
        channel = expected_channel

    rows: list[dict[str, Any]] = []
    events = payload.get("events")
    if isinstance(events, list):
        for event in events:
            if not isinstance(event, dict):
                continue
            tickers = event.get("tickers")
            trades = event.get("trades")
            if isinstance(tickers, list):
                for ticker in tickers:
                    if isinstance(ticker, dict):
                        rows.append(
                            _ticker_row(
                                channel=channel,
                                payload=payload,
                                event=event,
                                ticker=ticker,
                                received_at=received_at,
                            )
                        )
            if isinstance(trades, list):
                for trade in trades:
                    if isinstance(trade, dict):
                        rows.append(
                            _trade_row(
                                channel=channel,
                                payload=payload,
                                event=event,
                                trade=trade,
                                received_at=received_at,
                            )
                        )
            if channel == "heartbeats" and not tickers and not trades:
                rows.append(
                    _heartbeat_row(
                        channel=channel,
                        payload=payload,
                        event=event,
                        heartbeat=event,
                        received_at=received_at,
                    )
                )
        return rows

    message_type = payload.get("type")
    if message_type in {"ticker", "ticker_batch"} or channel in {"ticker", "ticker_batch"}:
        rows.append(
            _ticker_row(
                channel=channel if channel in {"ticker", "ticker_batch"} else str(message_type),
                payload=payload,
                event=None,
                ticker=payload,
                received_at=received_at,
            )
        )
    elif message_type in {"match", "last_match", "market_trades"} or channel == "market_trades":
        rows.append(
            _trade_row(
                channel="market_trades",
                payload=payload,
                event=None,
                trade=payload,
                received_at=received_at,
            )
        )
    elif message_type == "heartbeat" or channel == "heartbeats":
        rows.append(
            _heartbeat_row(
                channel="heartbeats",
                payload=payload,
                event=None,
                heartbeat=payload,
                received_at=received_at,
            )
        )
    return rows
