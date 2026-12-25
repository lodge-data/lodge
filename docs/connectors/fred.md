# FRED (St. Louis Fed) connector

The FRED connector polls https://api.stlouisfed.org/fred/ for the
configured economic time series and materializes their observations
into a single DataTable keyed by `(series_id, date)`.

A free FRED API key is required:
[fred.stlouisfed.org/docs/api/api_key.html](https://fred.stlouisfed.org/docs/api/api_key.html).

## 1. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| FRED API key | Yes | None | Free key from the link above. Stored encrypted. |
| FRED series IDs | Yes | None | Alphanumeric + underscore identifiers (e.g. `GDP`, `UNRATE`, `CPIAUCSL`). Max 50 per connector. |
| Initial backfill start (YYYY-MM-DD) | No | None | First sync only — ignore observations dated earlier than this. Subsequent syncs use the per-series cursor. |
| Output DataTable name | No | `fred_observations` | Display name for the materialized DataTable. |
| HTTP User-Agent | No | `LodgeFREDBot/1.0` | |
| Per-request timeout (seconds) | No | `30` | 5 - 120. |

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**FRED (St. Louis Fed)**.

## 3. Sync behavior

Each sync issues two requests per configured series:

1. `/fred/series?series_id=<id>` — pulls title, units, frequency, and
   seasonal-adjustment metadata
2. `/fred/series/observations?series_id=<id>&observation_start=<cursor>` —
   pulls every observation dated strictly after the per-series cursor

Per-series cursor is the most recently emitted observation date.
Revisions to already-emitted observations (FRED publishes revisions
for some series) are picked up on subsequent syncs when their
`observation_start` window still covers them; the upsert in
`finalize_sync` overwrites the prior row with the new value.

If a series_id is unknown, FRED returns HTTP 400 — the connector logs
a warning and skips that series for this sync (one bad ID does not
abort the others). The error taxonomy maps 400 to `config_invalid` so
the operator gets a clear "fix your series_ids" signal in the admin
UI.

## 4. Output DataTable

| Column | Type | Notes |
|---|---|---|
| `series_id` | string | FRED identifier. Part of primary key. |
| `date` | string | Observation date (`YYYY-MM-DD`). Part of primary key. |
| `value` | float | Observation value. `null` when FRED returned `"."` (missing). |
| `realtime_start` | string | Realtime window start from FRED's response. |
| `realtime_end` | string | Realtime window end from FRED's response. |
| `series_title` | string | Human-readable title from series metadata. |
| `units` | string | E.g. `"Percent"`, `"Billions of Dollars"`. |
| `frequency` | string | E.g. `"Daily"`, `"Quarterly"`. |
| `seasonal_adjustment` | string | E.g. `"Seasonally Adjusted Annual Rate"`. |
| `synced_at` | ISO timestamp | When this row was observed. |

## 5. Scope and limits

- The connector pulls the standard "lin" (linear) units, not the
  fully-adjusted variants. If you need percent-change or year-over-year
  transforms, compute them downstream in a Lodge transform.
- The `/fred/series/categories`, `/fred/releases`, and `/fred/tags`
  endpoints are out of scope for v1 — operators who want a guided
  catalog browser should use FRED's web UI to pick series IDs and then
  configure them here.
- Max 50 series per connector. Larger sets should split into multiple
  connectors so each stays within FRED's 120-request-per-minute rate
  limit even with worst-case parallel sync timing.

## Troubleshooting

**"FRED rejected the API key" on check_connection.**
The API key is wrong or revoked. Get a fresh key from
[fred.stlouisfed.org/docs/api/api_key.html](https://fred.stlouisfed.org/docs/api/api_key.html)
and update the connector's credentials.

**"FRED returned 400 for series_id=...".**
The series identifier does not exist in FRED's catalog. Check spelling
in [the FRED catalog](https://fred.stlouisfed.org/) — identifiers are
case-sensitive (`GDP`, not `gdp`).

**A series returns no observations after configuring a fresh connector.**
Check the **Initial backfill start** field. If the configured date is
after the series's most recent observation, no rows will land. Leave
the field blank for a full-history backfill, or use an earlier date.
