# RSS / Atom connector

The RSS / Atom connector polls public RSS 2.0, Atom 1.0, or RSS 0.9-1.0
feeds and materializes their entries into a single DataTable. One row
per entry, composite-keyed by `(feed_url, entry_id)`, so multiple feeds
can land in one table without primary-key collisions.

This connector pairs naturally with the Firecrawl connector: a pipeline
can curate "feeds I care about" into a DataTable, this connector pulls
each entry's metadata + summary, and Firecrawl scrapes the full article
body from each entry's `link` column.

## 1. Choose a seed mode

No credentials are required. The current connector version supports
public feeds only; feeds behind HTTP Basic Auth, paid Substack tokens,
or other authentication are out of scope.

The connector takes its feed URL list from one of two places, set by
**seed mode**:

- **`list`** — paste a static list of feed URLs in the config. Best
  for a curated set of known feeds.
- **`datatable`** — point at an existing Lodge DataTable in the same
  project plus a column name. Every sync re-reads that column, so an
  upstream pipeline that maintains "feeds I want" can drive the
  connector without operator intervention.

## 2. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| Seed mode | Yes | `list` | `list` or `datatable`. |
| Feed URLs | When seed_mode=list | None | List of `http://` or `https://` URLs. |
| Seed DataTable ID | When seed_mode=datatable | None | UUID of a DataTable in the same project. |
| Seed URL column | When seed_mode=datatable | None | Column in that DataTable whose values are feed URLs. |
| Output DataTable name | No | `rss_entries` | Display name for the materialized DataTable. |
| HTTP User-Agent | No | `LodgeRSSBot/1.0` | Override only when a host blocks the default. |
| Per-feed timeout (seconds) | No | `30` | 5 - 120. |
| Max entries per feed per sync | No | `200` | 1 - 2000. Caps a single feed's contribution to one sync. |
| Initial lookback window (days) | No | `30` | 1 - 3650. On the FIRST sync for a feed, skip entries older than this. Later syncs use the per-feed cursor. |

## 3. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**RSS / Atom**.

## 4. Sync behavior

The first sync for a given feed fetches the configured lookback window
(default 30 days). Later syncs use the connector's internal per-feed
cursor: only entries with `published_at` strictly greater than the
last seen timestamp are emitted.

Per-feed errors are logged and swallowed. A broken feed (HTTP 5xx, DNS
failure, malformed XML) skips that feed for the sync without affecting
the others. The connector logs a `WARNING` at the worker for each
skipped feed so an operator can spot persistent breakages.

The connector does not currently issue conditional GETs (`If-None-Match`
or `If-Modified-Since`). Each sync re-downloads the full feed body. RSS
bodies are small (typically less than 100KB) so the bandwidth cost is low, but
choose a sync interval of 60 minutes or more for polite behavior on
shared hosts; tighter intervals are appropriate for self-hosted feeds
you control.

## 5. Output DataTable

The materialized DataTable has these columns:

| Column | Type | Notes |
|---|---|---|
| `feed_url` | string | The configured feed URL. Part of primary key. |
| `feed_title` | string | Feed-level title from the feed metadata. |
| `entry_id` | string | `<guid>` (RSS) or `<id>` (Atom); falls back to `link`, then a stable hash. Part of primary key. |
| `title` | string | Entry title. |
| `link` | string | Canonical entry URL. |
| `published_at` | ISO timestamp | Used as the cursor field. UTC. |
| `updated_at` | ISO timestamp | Optional; Atom only. |
| `author` | string | When supplied by the feed. |
| `summary` | string | Short description / summary. |
| `content` | string | Full content body when the feed includes it (Atom `<content>`, RSS `<content:encoded>`). |
| `content_type` | string | `text/html` or `text/plain` when content is present. |
| `tags` | string | Comma-joined category terms. |
| `enclosure_url` | string | First enclosure URL (for podcasts). |
| `enclosure_type` | string | First enclosure MIME. |
| `fetched_at` | ISO timestamp | When the connector pulled this entry. |

Entries upsert on `(feed_url, entry_id)`. If a feed publisher edits an
entry in place (same `entry_id`, new `updated_at`), the row is updated
with the latest values on the next sync.

## Troubleshooting

**A feed returns zero entries on the first sync.**
The default initial lookback window is 30 days. Feeds whose most recent
entry is older than 30 days will return zero rows. Bump
**Initial lookback window** in the connector config.

**A feed fails with HTTP 401/403.**
The connector does not support authenticated feeds. If the feed truly
needs no auth and a host is still rejecting requests, try overriding the
**HTTP User-Agent** field — some hosts block the default UA string.

**A feed URL is rejected with "non-public address" or "metadata service hostname blocked".**
The connector refuses to fetch URLs that resolve to RFC1918 private
ranges, loopback, link-local (including cloud metadata services like
`169.254.169.254`), or other reserved address space. This prevents a
misconfigured connector from exfiltrating internal-service responses
into a DataTable. If you legitimately need to ingest from an internal
feed, expose it via a public reverse proxy or run a separate Lodge
deployment inside that network boundary.

**Entries duplicate after a feed is moved to a new URL.**
The primary key includes `feed_url`. A new URL produces new rows even
if the entries are identical, because `feed_url` differs. If you want to
deduplicate across URL changes, transform the table downstream to key
on `entry_id` alone.

**A feed has no `<guid>` and entries drift between syncs.**
The fallback chain is `<guid>` -> `<link>` -> SHA-1 of `(title, published)`.
Feeds that change titles or publication times in place will look like
new entries to the SHA-1 fallback. Operators with these feeds should
contact the feed publisher to add stable `<guid>`s, or accept the
duplication.
