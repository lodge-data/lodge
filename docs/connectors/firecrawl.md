# Firecrawl connector

The Firecrawl connector exposes five operations across Firecrawl's endpoints
behind a single Lodge connector type:

| Operation | What it does | One row per |
|---|---|---|
| `scrape` | Fetch a single URL and return its markdown/html/metadata. | URL |
| `extract` | Extract JSON-Schema-defined records from a known URL and validate them before materializing a DataTable. | (URL, extracted record) |
| `search` | Run a web search query and return ranked results (optionally with inline scraped markdown for each result). | (query, ranked result) |
| `map` | Walk a site's link graph and return every URL Firecrawl can reach, without fetching content. | (source URL, discovered URL) |
| `crawl` | Walk a site and scrape every reachable page (async, polled until done or a configurable timeout). | (start URL, crawled page) |

Each connector instance does exactly one operation, picked at creation
time. Want multiple operations against the same Firecrawl deployment?
Create one connector per operation.

Works with self-hosted Firecrawl by default, and can also target Firecrawl
Cloud (the SaaS at `https://api.firecrawl.dev`).

## 1. Pick a Firecrawl deployment

**Self-hosted Firecrawl.** Follow the [self-hosting guide](https://github.com/firecrawl/firecrawl/blob/main/SELF_HOST.md)
to bring up the Docker Compose stack. The server runs on
`http://localhost:3002` by default. Lodge's connector defaults to
`http://host.docker.internal:3002` so the Lodge API container can reach a
Firecrawl server on the Docker host. Leave the API key blank unless your
self-hosted instance enforces bearer auth.

**Firecrawl Cloud (SaaS).** Sign up at firecrawl.dev and copy your API
key. The key starts with `fc-`. Set **Firecrawl base URL** to
`https://api.firecrawl.dev`.

Both deployments are wire-compatible for every operation, so the
connector code is identical whether you target the SaaS or self-hosted.

### Agent-driven live research

Agents discover candidate URLs with the separate read-only `web_search` tool,
which uses DDGS by default or an operator-configured SearXNG instance, and
an organization's own Exa key when it has stored one (see
[System Config](../admin-panel/system-config.md)).
Codex is not a supported search provider. Existing agent or pipeline search
configuration selecting `codex` must be changed to `ddgs` or `searxng`.
They then use the Firecrawl deployment interactively through
`firecrawl_map`, `firecrawl_scrape`, and `firecrawl_extract`. Scheduled
pipelines can use the Firecrawl connector's `crawl` operation when every
reachable page should be ingested. Set
`LODGE_FIRECRAWL_DEFAULT_BASE_URL` to a URL reachable from both the API and
worker containers. An explicitly configured URL enables the tools by default;
set `LODGE_FIRECRAWL_ENABLED=false` to disable agent access intentionally.
The agent tools give up on a crawler connection after 5 seconds. When
`firecrawl_scrape` cannot get a page from the crawler, Lodge fetches the page
directly through its SSRF guard and returns `retrieval_method: direct_fetch`
with the crawler's error, so a firewalled or stopped crawler slows research
down instead of stalling it. Pages that need JavaScript or PDF conversion
still require the crawler.
Set `LODGE_FIRECRAWL_API_KEY` when the deployment requires bearer
authentication.

This separation is intentional: search engines discover candidate URLs;
Firecrawl retrieves, maps, crawls, and structurally extracts the selected
sources. A search-result snippet is a lead, not material evidence.

`firecrawl_extract` does not delegate reasoning back to Firecrawl. It validates
the requested schema, retrieves the page as markdown through ordinary Firecrawl
scraping, and pages the complete source to the active Codex agent in bounded,
overlapping chunks. Codex returns each chunk's complete records on the next
call; Lodge validates, deduplicates, and checkpoints them outside model context
so compaction cannot erase earlier athletes. After `source_truncated` becomes
false, Lodge refuses early validation, rejects schema drift, count-checks
recognizable official roster markup, validates the checkpointed record set, and
pages every validated record back without clipping. It attaches source URL,
retrieval time, record index, status, and error provenance. Codex materializes
only those validated records with its governed Lodge tools. This interactive
path therefore does not need a separate Firecrawl AI-provider key and does not
silently clip long source pages or validated records to the agent's normal
tool-history limit.

The Firecrawl source is AGPL-3.0. Lodge talks to Firecrawl over its HTTP API;
review Firecrawl's license and deployment terms before embedding or modifying
the Firecrawl server code itself.

## 2. Pick an operation

### `scrape`
Use when you have a known list of URLs and want each page's content as
markdown.

- **Items source**: URLs (`http(s)://...`).
- **Output**: one row per URL with `markdown`, optional `html` / `rawHtml`
  / `links` / `screenshot` depending on **Output formats**, plus
  `title`, `description`, `language`, `status_code`.
- **Primary key**: `url`. Re-scraping a URL upserts its row.

### `search`
Use when you want results from a web search query, optionally with
each result's content fetched inline in the same request.

- **Items source**: free-form query strings.
- **Output**: one row per result with `rank`, `url`, `title`,
  `description`. When **Scrape each search result** is on, each row
  also carries `markdown`.
- **Primary key**: `(query, url)`. Re-running a query upserts each
  rank's row.

### `extract`

Use when the exact page is known and its contents need to become typed rows
instead of page-level markdown.

- **Items source**: URLs (`http(s)://...`).
- **Request**: Firecrawl `/v2/scrape` JSON mode with the configured JSON Schema
  and optional extraction instructions.
- **Contract**: the schema must describe an object with a `records` array
  (or the configured records field). Each array item must be an object with
  scalar string, number, integer, boolean, nullable scalar, or enum properties.
- **Output**: one row per validated record. Lodge adds
  `lodge_source_url`, `lodge_retrieved_at`, `lodge_record_index`,
  `lodge_extraction_status`, and `lodge_extraction_error`.
- **Validation**: Lodge validates the complete Firecrawl JSON response locally
  before materialization. Contract violations fail the sync; they are never
  silently accepted as rows.
- **Primary key**: configurable extracted/provenance columns. The default is
  `(lodge_source_url, lodge_record_index)`.

Firecrawl Cloud supports JSON extraction with the connector's Firecrawl API
key. A self-hosted Firecrawl instance must also have an extraction-capable AI
provider configured; Firecrawl's self-host guide requires `OPENAI_API_KEY` for
JSON scrape formats. Lodge's local sidecar maps
`FIRECRAWL_OPENAI_API_KEY`, `FIRECRAWL_OPENAI_BASE_URL`, and
`FIRECRAWL_MODEL_NAME` into those Firecrawl settings without writing the
credential into its generated Compose file. If Firecrawl returns success
without `data.json`, Lodge fails the sync as a contract violation.

For self-hosted connectors, enable **Self-hosted extraction provider
configured** only after that provider is actually available. Without this
explicit capability, Pipeline will not author a managed `extract`
connector node. It routes schema extraction to a build-mode agent task using
`firecrawl_extract`, which scrapes normally, pages the full source to Codex,
and validates the complete records locally before materialization. Existing
workflows that reference an unconfigured native extraction connector receive
the same actionable replacement instruction instead of repeatedly retrying the
node.

Example roster contract:

```json
{
  "type": "object",
  "properties": {
    "records": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "name": {"type": "string"},
          "season": {"type": "string"},
          "class_year": {"type": ["string", "null"]},
          "height": {"type": ["string", "null"]},
          "hometown": {"type": ["string", "null"]},
          "bio_url": {"type": ["string", "null"]}
        },
        "required": ["name", "season"],
        "additionalProperties": false
      }
    }
  },
  "required": ["records"],
  "additionalProperties": false
}
```

### `map`
Use when you want the link graph of a site -- every URL reachable from
a starting page, with no content fetching. Fast.

- **Items source**: starting URLs.
- **Output**: one row per discovered link with `source_url` (the
  starting URL) and `found_url`. **Map substring filter** narrows the
  result server-side.
- **Primary key**: `(source_url, found_url)`.

### `crawl`
Use when you want every reachable page on a site, with content. This
is the heavyweight option -- Firecrawl runs the crawl asynchronously
and Lodge polls until the crawl finishes or **Max crawl wait** is hit.

- **Items source**: starting URLs.
- **Output**: one row per crawled page with `crawl_source_url`, `url`,
  `markdown`, `title`, `description`, `status_code`, plus `crawl_id`
  and `completed_pages` for traceability.
- **Primary key**: `(crawl_source_url, url)`.
- **Timeout behavior**: if the crawl doesn't finish before
  **Max crawl wait** seconds, completed pages still materialize and a
  `status="partial"` row is appended with the Firecrawl crawl id. The
  remaining pages either land on the next sync (Firecrawl keeps the
  crawl running server-side until its own timeout) or can be fetched
  manually via the Firecrawl dashboard using that crawl id.

## 3. Pick the items source

Both seed modes work for every operation.

### Seed mode `list`
Items live in the connector config. Best for fixed inputs.

### Seed mode `datatable`
Items are read from a column of an existing Lodge DataTable in the
same project. Every sync re-reads the column, so an upstream pipeline
that populates URLs or queries can drive the next Firecrawl run
without anyone touching the connector config. Cross-project
DataTable lookups are refused even for admin operators.

For `scrape` / `map` / `crawl`, rows that aren't `http(s)://` strings
are dropped silently. For `search`, every non-blank string in the
column is used verbatim.

## 4. Configure the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**Firecrawl**.

### Common fields

| Field | Required | Default | Notes |
|---|---:|---|---|
| API key | For SaaS | None | Your `fc-...` key for the SaaS. Leave blank for the default self-hosted Firecrawl unless that instance enforces bearer auth. |
| Operation | Yes | `scrape` | One of `scrape`, `search`, `map`, `crawl`. |
| Items source | Yes | `list` | `list` or `datatable`. |
| Items | When `list` | None | URLs or queries depending on operation. |
| Seed DataTable ID | When `datatable` | None | UUID of an existing DataTable in this project. |
| Seed column | When `datatable` | None | Column holding the items. |
| Firecrawl base URL | No | `http://host.docker.internal:3002` | Default self-host target from the Lodge API container. Use `https://api.firecrawl.dev` for Firecrawl Cloud. |
| Output DataTable name | No | Per-operation default | Default depends on the operation. |
| Per-request timeout (s) | No | `60` | `5..300`. |

### Scrape / scrape-of-search-results / crawl

| Field | Default | Notes |
|---|---|---|
| Output formats | `[markdown]` | Subset of `markdown`, `html`, `rawHtml`, `links`, `screenshot`. |
| Only main content | `true` | Passed through to Firecrawl's `onlyMainContent`. |
| Concurrent scrape requests | `8` | For `scrape`, fetches up to this many DataTable/list URLs concurrently (range 1–32) while preserving source order in the output. Other operations remain serial. |

### Extract-specific

| Field | Default | Notes |
|---|---|---|
| Extraction table contract | Required | JSON Schema defining the records array and its scalar DataTable columns. |
| Records array field | `records` | Top-level field containing the extracted row objects. |
| Extraction instructions | None | Optional prompt guidance; the JSON Schema remains authoritative. |
| Upsert key columns | Source URL + record index | Optional extracted or Lodge provenance columns used for repeatable upserts. |
| Self-hosted extraction provider configured | `false` | Enable only when self-hosted Firecrawl has an AI provider for native JSON extraction; otherwise Pipeline uses the Codex agent path. |

### Search-specific

| Field | Default | Notes |
|---|---|---|
| Search results per query | `10` | `1..50`. |
| Search language | `en` | |
| Search country | `us` | |
| Scrape each search result | `false` | When on, each result row carries its `markdown`. |

### Map-specific

| Field | Default | Notes |
|---|---|---|
| Map links per source URL | `5000` | `1..50000`. |
| Include subdomains | `false` | |
| Map substring filter | (none) | Server-side filter; Firecrawl returns only matching links. |

### Crawl-specific

| Field | Default | Notes |
|---|---|---|
| Max pages per crawl | `100` | `1..5000`. Hard cap per starting URL. |
| Max crawl depth | `2` | `1..10`. |
| Max crawl wait (seconds) | `600` | `30..3600`. Total polling budget per crawl. |
| Crawl poll interval (seconds) | `5` | `1..60`. |
| Allow external links | `false` | When off, the crawl stays on the start URL's domain. |

## 5. Sync behavior

Each sync resolves the items list (either reading the static config
list or re-reading the seed DataTable column), runs the configured
operation per item, and upserts the resulting rows into the output
DataTable. A maximum of 5000 items are processed per sync; split
larger workloads across multiple connectors.

Scrape requests retry transient network errors and HTTP
408/425/429/5xx responses with bounded exponential backoff. An
individual URL that still fails materializes as an error row; it does
not replay URLs that already succeeded during an uninterrupted run.

Long `scrape` jobs upsert fetched pages every 32 resolved URLs after the first
successful response and then checkpoint the owning job's next URL. An initial
error-only prefix is retained until a success appears so an all-error run never
replaces a valid table. If a worker
restart redelivers that same job, Lodge reconciles its visible counters to the
last durable checkpoint and resumes there; only the final uncheckpointed batch
can be requested again. The checkpoint also fingerprints the ordered seed list,
so a later scheduled sync or a changed/reordered seed table starts a complete
new pass instead of inheriting an unrelated cursor. Intermediate batch events
defer downstream pipeline dispatch; the final batch releases normal downstream
processing.

Per-item failures (single URL 4xx, invalid scrape JSON, search 5xx,
map empty, crawl failed) materialize as error rows rather than aborting the sync.
401/403 from Firecrawl always abort the sync and surface as
`auth_revoked` so the operator can re-enter the key.

## Troubleshooting

**`Firecrawl rejected the API key.`**
The bearer token is wrong, or your SaaS plan doesn't have access to
the endpoints you're calling (search/crawl require paid plans on the
SaaS as of 2025). Verify the key in the Firecrawl dashboard or
generate a new one.

**`Seed DataTable {id} has no column named {column}.`**
The column you configured isn't in the seed DataTable's schema. Check
the table's columns in Lodge and update the connector config. Names
are case-sensitive.

**Sync completes with zero rows.**
For `seed_mode="datatable"`, the configured column contained no usable
entries (no `http(s)://` strings for scrape/map/crawl; no non-blank
strings for search). For `seed_mode="list"`, the configured list was
empty. Lodge logs a warning on the connector job.

**Crawl finishes with one `status="partial"` row and few real pages.**
The crawl hit your **Max crawl wait** before Firecrawl finished. Raise
**Max crawl wait** (up to 3600 seconds), lower **Max pages per crawl**,
or lower **Max crawl depth**. The completed pages are already in the
DataTable; the crawl id on the partial row lets you fetch the
remainder from the Firecrawl dashboard if needed.

**Self-hosted Firecrawl returns 404 on `/v1/team/credit-usage`.**
That endpoint is SaaS-only. The connector's connection check tolerates
the 404 so self-hosted setups still see "OK" -- the actual operation
endpoints are what matter.
