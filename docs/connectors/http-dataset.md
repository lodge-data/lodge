# HTTP Dataset

The HTTP Dataset connector imports one public CSV, JSON, JSONL, HTML table,
ZIP, or GZIP dataset into a Lodge table. A single-request download preserves
its complete response as one checksummed file asset. Paginated requests and
parameter sweeps do not create one project file per API response page.

Configure a stable public URL, format, text encoding, output table name,
primary-key columns, and the columns whose disappearance must fail the sync.
UTF-8 is the default; Windows-1252 and Latin-1 are available for authoritative
legacy exports that declare those encodings. JSON sources may
select an array through a dot-separated records path. ZIP sources must name the
member to parse. GZIP sources use `gzip_csv`, `gzip_json`, or `gzip_jsonl` and
must contain one compressed dataset rather than an archive of named members.
HTML sources select a table by zero-based `html_table_index`; multi-row headers
are expanded deterministically with ` / ` and line breaks inside cells are
preserved.

Downloads are bounded by `max_download_bytes`, validated against private-network
access, and materialized without truncating field values. For paginated requests
and parameter sweeps, the limit applies independently to each response and its
decompressed page because each page is committed and released before the next
request. The complete sync may therefore exceed that byte count without growing
worker memory by the same amount. A changed, malformed, or over-budget response
fails the run instead of silently reporting a partial table as complete.

Paginated requests and parameter sweeps commit each successfully parsed page to
the table before advancing the durable request cursor. If the upstream API
rate-limits a later page, a worker retry or later sync resumes at the last
committed page boundary. Replaying a page is idempotent, so a worker failure
between the table commit and cursor checkpoint cannot duplicate rows. An
incomplete run therefore leaves an explicitly resumable partial table instead
of discarding every page fetched before the failure. Page bodies are not added
to the project as individual file assets; the connector configuration, durable
cursor, table transactions, and job history retain the operational audit trail.

Snapshot syncs replace the prior table contents, then append the remaining
batches under one sync-scoped idempotency key. `materialization_batch_rows`
controls the bounded transaction size from 1,000 to 100,000 rows and defaults
to 25,000. Use `source_row_number_column` when an authoritative file has no
lossless natural key: Lodge adds a stable one-based source ordinal before
primary-key validation and rejects the sync if that name collides with a real
source column.

Some public agencies place browser checks in front of otherwise public files.
Set `request_profile` to `browser_compatible` only when a
normal HTTP request is rejected by that source. Lodge still validates every
redirect, enforces the same private-network and download-size boundaries, and
stores the complete response before parsing it. A browser profile changes the
TLS and request fingerprint; it does not weaken URL or payload validation.

## Dated file drops

Some publishers expose no query API: they post one file per day at a URL that
embeds the date, publish tomorrow's file some time today, and keep earlier days
available. Set `date_window` to read such a feed. Each `{date}` (yyyy-mm-dd) or
`{date:<strftime>}` placeholder in `dataset_url`, and in string values of
`request_body`, is filled once per calendar date from the sync day plus
`start_offset_days` through the sync day plus `end_offset_days`, inclusive and
oldest first:

```json
{
  "timezone": "America/New_York",
  "start_offset_days": -3,
  "end_offset_days": 1,
  "label": "market_date",
  "missing": "skip"
}
```

with a URL such as `https://example.org/reports/{date:%Y%m%d}_prices.csv`.

- `timezone` is the IANA zone that decides which calendar day the sync runs
  on (default `UTC`).
- `label` names a column that records the file's date on every row it
  produced. Include it in `primary_key` when the same entity appears in every
  day's file, so each day upserts its own rows.
- `missing: "skip"` records a 404 or 410 for a date's file under the sync's
  `skipped_dates` instead of failing, so a not-yet-published file does not
  break the sync. Any other HTTP error still fails. The default, `fail`,
  treats a missing file as an error.
- A window covers at most 400 dates; a backfill is a large negative
  `start_offset_days`. Dates are an outer loop around `parameter_sweep` and
  `pagination`, and the dates times sweep combinations are capped at 1,000.
- Every date is committed through the same durable page boundary as
  paginated requests, and `max_download_bytes` applies to each date's file.
  A retry on the same day resumes at the last committed date; a run on a later
  day covers different files and starts a new pass.
- The connection check probes the oldest window date; with `skip`, a missing
  file there still counts as a reachable source.

## Report-style CSVs and row filters

`csv_header_row` is the 0-based line of the real header in a `csv`, `zip_csv`,
or `gzip_csv` file. Title, date, and note lines above it are ignored, and blank
lines are skipped. A file whose header is its fifth line uses `4`.

`row_filter` keeps only rows whose `column` matches, before anything is written
to the table. Give exactly one of `pattern`, a regular expression that must
match the whole value (use `ALTE\..*` for a prefix), or `values`, a list of
exact strings. The sync fails if the column is not in the data, naming the
columns that are. Source row numbers still count every row in the file, and
a page whose rows are all filtered out does not end a paginated walk.
