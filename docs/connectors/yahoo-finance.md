# Yahoo Finance connector

The Yahoo Finance connector polls public chart data for configured
tickers. By default it materializes bars as DataTables and uses
connector cursor state to avoid re-ingesting bars it has already seen.

## 1. Choose tickers and cadence

No credentials are required.

| Field | Required | Default | Notes |
|---|---:|---|---|
| Tickers | Yes | None | Symbols such as `AAPL`, `MSFT`, `GOOGL`, or `^GSPC`. |
| Range | No | `3mo` | One of `1d`, `5d`, `1mo`, `3mo`, `6mo`, `1y`, `2y`, `5y`, `10y`, `ytd`, or `max`. |
| Interval | No | `1d` | Use `1m`, `5m`, `15m`, or `60m` for live-ish polling; daily intervals are better for slower schedules. |
| Materialize tables | No | `true` | When on, bars land in DataTables. When off, records are ingested as documents. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**Yahoo Finance**.

## 3. Sync behavior

The first sync fetches the configured range. Later syncs skip bars at
or before the last seen timestamp. Tight schedules only produce new
rows when the selected interval and provider feed have newer bars.

## Troubleshooting

**A ticker returns no rows.**
Confirm the Yahoo symbol is valid, including prefixes such as `^` for
indexes.

**Tight polling appears idle.**
Use an intraday interval. Daily bars will not change meaningfully on a
five-minute schedule.

