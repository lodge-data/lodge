# Web Pages connector

The Web Pages connector fetches a registry of public page URLs into one durable
DataTable. It is the default source for repeatable page collections such as
rosters, profiles, public records, and product catalogs.

## Configure the source

Choose either direct URLs or a DataTable and URL column. DataTable-backed input
retains the other seed-row values in `input_metadata`, so downstream parsers can
join each response back to its school, season, entity, or source record without
hardcoded connector batches.

Retrieval defaults to **Automatic**:

- normal HTML, plain text, JSON and CSV use bounded native HTTP;
- blocked, request-failed, or JavaScript-shell pages fall back to Firecrawl;
- a prior `retrieval_method=firecrawl` value in the input registry skips the
  failed native attempt on later runs;
- `http_only` and `firecrawl_only` remain available for explicit operator control.

Set global and per-host concurrency independently. The per-host limit prevents a
large registry from overwhelming one site while unrelated hosts continue in
parallel. Page size and request timeout are bounded.

## Durable output

The output upserts by canonical requested URL in batches. Each committed row
records requested and final URL, status, HTTP code, retrieval method, fallback
reason, timestamps, timing, content type and hash, cache validators, extracted
text/Markdown, HTML, links, seed metadata, and an operator-readable error.

An interrupted sync resumes after its last committed batch for the same job and
URL registry. Completed batches are queryable before the full run finishes.

## Pipeline design

Keep collection and parsing separate:

1. maintain one source registry DataTable;
2. fetch it with Web Pages;
3. parse stable page families with deterministic Python operations;
4. validate and quarantine exceptions;
5. attach sources and materialize ontology facts through the governed boundaries.

Use an agent only for bounded semantic ambiguity. Do not use an agent to own the
URL loop or create one connector per batch.
