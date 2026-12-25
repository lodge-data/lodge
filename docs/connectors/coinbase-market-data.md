# Coinbase Market Data connector

The Coinbase Market Data connector captures public Coinbase WebSocket
market-data events and, by default, materializes them as DataTables. It
is useful for testing tighter sync schedules and live-ish operational
pipelines without storing exchange credentials.

## 1. Choose products and channels

No credentials are required. Configure a small allowlist:

| Field | Required | Default | Notes |
|---|---:|---|---|
| Product IDs | Yes | None | Product IDs such as `BTC-USD` or `ETH-USD`. |
| Channels | No | `ticker_batch`, `market_trades`, `heartbeats` | Public Coinbase channels to capture. |
| Capture seconds | No | `15` | How long each sync listens to each channel. |
| Max records per sync | No | `1000` | Upper bound per sync run. |
| Materialize tables | No | `true` | When on, rows land in DataTables. When off, events are ingested as documents. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**Coinbase Market Data**.

## 3. Sync behavior

With `materialize_tables=true`, each sync upserts captured events into
DataTables keyed by product, channel, and timestamp-like identifiers.
This connector declares live-capture and streaming support in its
backend metadata, and supports manual, scheduled, and stream-triggered
runs.

For tight sync testing, keep product and channel lists small. The
default minimum sync interval is five minutes; shorter schedules should
be reserved for local or controlled deployments.

## Troubleshooting

**A sync creates no rows.**
Confirm the product IDs are valid Coinbase product IDs and that the
selected channels emit data for those products.

**The connector generates too much data.**
Reduce `capture_seconds`, `max_records_per_sync`, channels, or product
IDs before enabling a tight schedule.

