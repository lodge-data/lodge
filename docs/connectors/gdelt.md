# GDELT connector

The GDELT connector polls the GDELT Project's
[DOC 2.0 API](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/)
for operator-supplied search queries and materializes matched articles
into a single DataTable keyed by `(query, url)`.

No credentials required. GDELT's DOC API is unauthenticated and rate-
limited per IP at roughly 1 request per second.

## 1. Write a GDELT query

GDELT's query language supports free text, exact phrases, boolean
operators, and a rich set of filters (theme tags, geographic scopes,
language filters, source-country restrictions).

Example queries:

| Use case | Query |
|---|---|
| Mentions of a company | `"Anthropic"` |
| News from US sources only | `Anthropic sourcecountry:US` |
| Spanish-language coverage | `huracán sourcelang:spanish` |
| Climate news mentioning a country | `(climate OR "global warming") sourcecountry:BR` |

Test queries at
[gdeltproject.org/api/docs](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/)
before configuring them in Lodge.

## 2. Configure

| Field | Required | Default | Notes |
|---|---:|---|---|
| GDELT DOC API queries | Yes | None | List of query strings. Each becomes a stream with its own cursor. Max 10 per connector. |
| Lookback window | No | `1d` | One of `15min`, `1h`, `6h`, `12h`, `1d`, `3d`, `1w`, `2w`, `1m`, `3m`. |
| Max articles per query per sync | No | `100` | 1 - 250. GDELT caps ArtList responses at 250. |
| Output DataTable name | No | `gdelt_articles` | |
| HTTP User-Agent | No | `LodgeGDELTBot/1.0` | |
| Per-request timeout (seconds) | No | `60` | 5 - 120. |

## 3. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**GDELT**.

## 4. Sync behavior

Each sync issues one DOC API request per configured query. The
response is the matching articles within the configured `timespan`,
sorted DateDesc (newest first). The per-query cursor (`latest_seendate`)
advances to the latest emitted article's `seendate_iso`, so subsequent
syncs only emit articles that GDELT saw after the cursor.

GDELT's `seendate` is the *time GDELT indexed the article*, not the
article's publish time. This is what you want for monitoring use
cases: an article published 3 days ago that GDELT just indexed
(because a new news source picked it up) will be emitted as a fresh
row.

Per-query errors (400 query rejected, 5xx GDELT outage) are logged
and skipped; other queries in the same sync still land.

## 5. Output DataTable

| Column | Type | Notes |
|---|---|---|
| `query` | string | The configured query string this row matched. Part of primary key. |
| `url` | string | Article URL. Part of primary key. |
| `url_mobile` | string | Optional mobile-friendly URL when GDELT supplies one. |
| `title` | string | Article title. |
| `seendate` | string | GDELT's compact `YYYYMMDDTHHMMSSZ` form. |
| `seendate_iso` | ISO timestamp | Parsed from seendate. Used as cursor. |
| `domain` | string | E.g. `nytimes.com`. |
| `language` | string | E.g. `English`, `Spanish`. |
| `source_country` | string | E.g. `United States`. |
| `social_image` | string | Open-graph image URL when present. |
| `synced_at` | ISO timestamp | When the row was observed. |

## 6. Scope and limits

- v1 uses the **DOC API ArtList mode only**. Other modes
  (`TimelineVol`, `ImageCollage`, etc.) return non-tabular shapes
  and are out of scope.
- The full GDELT Events 2.0 firehose
  (`data.gdeltproject.org/gdeltv2/`) is a separate connector shape —
  one CSV file every 15 minutes, multi-GB per day — and **not**
  what this connector ingests.
- Per-query cap (250 articles, GDELT's API maximum). Lookback
  window cap (`3m`). Queries that match more than 250 articles in
  the lookback window will truncate to the most recent 250.
- Article *content* is not fetched. The connector stores the URL +
  metadata only. Pair this with the Firecrawl connector via the
  `datatable` seed mode to scrape article bodies into a downstream
  table.

## Troubleshooting

**"GDELT DOC API rejected the query (HTTP 400)".**
The query string is malformed (unbalanced quotes, unsupported
operator, typo in a `sourcecountry:` code). Test the query at
gdeltproject.org first.

**"GDELT DOC API rate-limited the connection check".**
GDELT's DOC API limits each IP to roughly 1 request per second. Two
quick syncs in the same minute can trip this. The connector
respects `Retry-After` from rate-limit responses.

**Articles I expect to see aren't appearing.**
GDELT's indexer has a 5-15 minute lag from article publish time. An
article that just went up won't appear immediately. Bump the
`timespan` to widen the lookback window if needed.

**Rows duplicate when I change a query slightly.**
The composite key includes the query string. A query of `"climate"`
and a query of `"climate change"` produce separate rows for the same
article. This is by design — different queries are different facets
of the same content. Deduplicate downstream with `SELECT DISTINCT url`.
