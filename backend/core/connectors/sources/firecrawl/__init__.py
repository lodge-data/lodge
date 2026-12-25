"""Firecrawl connector source.

One connector type, four operations against a Firecrawl server (self-hosted
by default, or SaaS at ``https://api.firecrawl.dev``). Operators pick the
operation at connector creation and each instance does that one operation
per sync.

Supported operations
====================

- ``scrape`` -- POST ``/v1/scrape`` per URL. One DataTable row per URL
  with the page's markdown/html/metadata. Items = URLs.
- ``extract`` -- POST ``/v2/scrape`` per URL with a JSON Schema. One
  DataTable row per validated extracted record, with source provenance.
- ``search`` -- POST ``/v1/search`` per query. N DataTable rows per
  query (one per ranked result) with title/url/description and
  optional inline-scraped markdown. Items = query strings.
- ``map`` -- POST ``/v1/map`` per URL. N DataTable rows per source URL
  (one per discovered link). No content fetched, just the link graph.
  Items = URLs to map.
- ``crawl`` -- POST ``/v1/crawl`` per URL, then poll ``/v1/crawl/{id}``
  until done or a configurable timeout. N DataTable rows per source
  URL (one per crawled page) with markdown/title/status. Items = URLs
  to start the crawl from. Bounded by ``crawl_max_wait_seconds`` and
  ``crawl_limit`` so a sync run cannot strand the worker on a runaway
  crawl; if the cap is hit, completed pages still materialize and
  a ``status="partial"`` row records the crawl id.

Seed modes (items source)
=========================

- ``list`` -- ``config.seed_items`` holds the items verbatim. Best for
  fixed inputs.
- ``datatable`` -- ``config.seed_datatable_id`` plus ``config.seed_column``
  point at an existing Lodge DataTable in the same project. Every sync
  re-reads that column so an upstream pipeline that populates URLs or
  query strings can drive the next Firecrawl run.

Firecrawl SaaS and self-hosted are wire-compatible across every
operation: same URL paths, same payloads, same bearer-token auth.
Self-hosted deployments can run without a bearer key; Firecrawl Cloud
requires one. ``api_base_url`` switches the deployment target.

Tabular materialization captures each ``StreamRecord`` in a source-level
accumulator while the stream loop iterates; ``finalize_sync`` commits the
batch as a single DataTable transaction (upsert by operation-specific
primary key).
``state_mode="internal"`` and ``emit_documents=False`` keep the worker
on the cursor-aware, tabular-only path -- the artifacts gallery never
sees one Document per scraped page.

"""

from __future__ import annotations

from backend.core.connectors.sources.firecrawl.config import (
    FIRECRAWL_DEFAULT_BASE_URL,
    FIRECRAWL_SAAS_BASE_URL,
    OPERATION_CRAWL,
    OPERATION_EXTRACT,
    OPERATION_MAP,
    OPERATION_SCRAPE,
    OPERATION_SEARCH,
    FirecrawlConfigError,
)
from backend.core.connectors.sources.firecrawl.source import FirecrawlSource
from backend.core.connectors.sources.firecrawl.stream import FirecrawlStream

__all__ = [
    "FIRECRAWL_DEFAULT_BASE_URL",
    "FIRECRAWL_SAAS_BASE_URL",
    "OPERATION_CRAWL",
    "OPERATION_EXTRACT",
    "OPERATION_MAP",
    "OPERATION_SCRAPE",
    "OPERATION_SEARCH",
    "FirecrawlConfigError",
    "FirecrawlSource",
    "FirecrawlStream",
]
