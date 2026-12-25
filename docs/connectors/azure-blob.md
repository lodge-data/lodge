# Azure Blob Storage connector

The Azure Blob Storage connector enumerates one container or prefix and
ingests its files through Lodge's normal document and table pipeline. Listing
is paged, so the connector does not accumulate every blob's metadata in memory.
To create or replace blobs, enable object writes and provide storage data write access. Replacement requires the reviewed ETag.

## Authentication

Prefer an Azure identity with `Storage Blob Data Reader` scoped to the source
container. Leave connector credentials blank to use `az login` during local
development or the Lodge workload's managed identity in deployment.

A read/list SAS token or connection string may be entered as an encrypted
connector secret when ambient identity is unavailable. Do not grant write or
delete permissions to a source-only connector.

## Configuration

In **Admin -> Connectors -> Add connector**, choose **Azure Blob Storage** and
set:

| Field | Required | Example |
|---|---:|---|
| Storage account URL | Yes | `https://myaccount.blob.core.windows.net` |
| Container | Yes | `imports` |
| Blob prefix | No | `archive/` |

Configure per-category ingestion in the same way as S3, Google Drive, and
OneDrive. Use `extract` for documents, `tables` for supported spreadsheets,
and `register` when the original should be retained for a later transform.

### Difficult scanned PDFs

The default document engine uses native parsing and bounded Tesseract OCR. For
scans where layout, handwriting, stamps, marginal notes, or degraded text make
that insufficient, set **Document extraction -> Extraction engine** to **Codex
Vision**. This mode requires a vision-capable ChatGPT Codex model and a valid
`codex login` available to the worker through `CODEX_HOME` (or the worker
user's `~/.codex/auth.json`). It does not fall back to another generative model.
The **Codex model** field lists the enabled vision-capable Codex models that the
deployment can currently run. Leave it on `auto` to use Lodge's preferred model,
or select a specific model to pin every page and verification call. A pinned
model that later becomes disabled or unavailable stops the job with an explicit
configuration error instead of silently switching models.

Codex Vision renders and transcribes each page as a complete independent unit.
The `flagged` verification setting makes a second visual pass only when the
first pass marks the page for review; `all` independently checks every page.
Each page is checkpointed immediately when it finishes, including the complete
model response, response identifier, source and page hashes, model, prompt
version, render settings, review status, and page number. Cancelled or
interrupted jobs therefore resume without retranscribing matching completed
pages. Changing the source bytes, model, prompt version, verification setting,
detail level, or DPI invalidates those checkpoints.

**Parallel extraction tasks** is one global concurrency budget across the
connector sync. Lodge processes multiple documents concurrently and shares the
same limit across their page transcriptions, so a value of `6` permits at most
six active Codex page tasks rather than six documents each spawning six calls.
The default is `4`; reduce it when a deployment has tight memory or model rate
limits, or increase it up to `16` for higher-throughput bulk extraction. Files
may finish out of order, but Lodge only advances the file checkpoint across a
contiguous completed range. Pages checkpoint as soon as they finish, while each
final document and review list remain in source-page order. Worker timeouts enter
the normal transient retry path and reuse durable page and document checkpoints.

Start with a prefix containing one representative document and inspect its
page text and review flags before widening the connector scope. `all` provides
the strongest verification and approximately doubles visual model calls.

## Capacity boundary

The connector does not stage files on local disk, and an Azure-backed Lodge
deployment stores retained originals in Blob Storage. Each concurrent document
is still read fully into worker memory before parsing. Size worker memory for
the largest expected set of concurrently active files, or reduce **Parallel
extraction tasks**, even though total project size no longer consumes VPS disk.
