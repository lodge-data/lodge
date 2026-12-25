# CoinGecko connector

The CoinGecko connector polls public market-chart data for configured
coins. By default it materializes price and volume observations as
DataTables; it can also emit document records when table materialization
is disabled.

## 1. Choose coins and window

No credentials are required for the current public API path.

| Field | Required | Default | Notes |
|---|---:|---|---|
| Coin IDs | Yes | None | CoinGecko slugs such as `bitcoin` or `ethereum`; these are not ticker symbols. |
| vs currency | No | `usd` | ISO currency such as `usd`, `eur`, or `gbp`. |
| Days | No | `30` | One of `1`, `7`, `14`, `30`, `90`, `180`, `365`, or `max`. |
| Materialize tables | No | `true` | When on, observations land in DataTables. When off, records are ingested as documents. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**CoinGecko**.

## 3. Sync behavior

The first sync fetches the configured history window. Later syncs use
the connector's internal cursor state to avoid re-ingesting observations
at or before the last seen timestamp.

Use `days=1` when testing tight schedules. The connector still polls the
configured window before cursor filtering, so large windows are better
for backfills than frequent syncs.

## Troubleshooting

**A coin returns no data.**
Use the CoinGecko coin slug, not the exchange ticker. For example, use
`bitcoin`, not `BTC`.

**Rows are not changing on every sync.**
The provider only publishes new observations at its own cadence. Tight
polling cannot create new market data before CoinGecko exposes it.

