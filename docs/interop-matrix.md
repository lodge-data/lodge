# Import / Export Interoperability Matrix

This page is the single source of truth for **what data formats Lodge speaks** and **which asset kinds support each direction** (read, write, both). Operators evaluating Lodge against an institutional retention policy or a grant data-management plan use this matrix to confirm the data does not become trapped — every research artifact has at least one open-format escape hatch.

If you are looking for the wire-level API surface, see [`docs/openapi.json`](openapi.json) (OpenAPI 3.x); this page reframes the same surface around format intent.

## Format-by-format support

| Format | Direction | Notes |
|---|---|---|
| **CSV / Excel** | Import (datatables), Export (admin reports) | The Library stores uploads through `POST /api/projects/{project_id}/files/upload`, then promotes recognized CSV and Excel files through `POST /api/projects/{project_id}/files/{file_id}/promote` with schema inference. The original File remains the byte authority. The direct `POST /api/tables/upload` endpoint remains available for integrations. Admin billing reports export at `GET /api/admin/billing-reports?format=csv`. Datatable rows are available through API preview/read surfaces, not a dedicated CSV row-export endpoint. |
| **Library ZIP** | Export | `POST /api/projects/{project_id}/library/transfers` queues complete original files, document structures, office packages and attachments, authored workbooks, videos, model source with its original base bundle and manifest, or credential-safe configurations. Jobs expose progress and cancellation; unsupported complete formats are refused before copying starts. ZIP archives contain a full-name manifest with member byte counts and SHA-256 hashes. Short-lived download capabilities recheck the initiating viewer, project policy, original restrictions and every source before and after staging. Failed or cancelled uploads are reclaimed, with durable cleanup retries after storage failures. |
| **JSONL** | API JSON; archival JSON files | List endpoints return paginated JSON. The BagIt archive includes structured JSON payloads for project metadata, publications, reports, IRB metadata, and the manifest. There is no standalone JSONL export endpoint today. |
| **Parquet** | Internal canonical table storage | DataTable writes commit immutable Parquet transaction blobs to object storage and advance `DataTable.live_transaction_id`. Postgres metadata tracks table identity, schema, branches, and the current transaction pointer; row previews and downstream tools read through the table transaction layer. Operators do not directly download Parquet today, but Parquet is the canonical durable representation for DataTable row snapshots. Python transforms also produce Parquet outputs before materialization. |
| **BagIt** | Export | Project archival bundle at `GET /api/projects/{project_id}/archive/bagit`. Conforms to RFC 8493 with manifest-sha256 + tagmanifest-sha256. The current bag includes project metadata, IRB metadata when present, asset counts, publications, reports, and rendered DMP files. It does not yet include every asset body or lineage manifest. |
| **JSON-LD** | Export | Publications surface citation metadata as schema.org JSON-LD at `GET /api/publications/{id}/jsonld` (media type `application/ld+json`). Drives Google Dataset Search indexing + DataCite/Datahub harvest. |
| **OAI-PMH** | Export | Publications expose the standard OAI-PMH harvesting verbs (`ListIdentifiers`, `GetRecord`, etc.) at `GET /api/oai?verb=...` so institutional repositories can pull metadata on a schedule. |
| **DataCite** | Export | Publications mint DOI-resolvable metadata via `POST /api/publications/{publication_id}/doi` for tenants configured with a DataCite prefix. |
| **REST API** | Both | Every read + write goes through the REST surface. The supported integration surface is pinned at [`docs/openapi.json`](openapi.json); the running server serves its complete spec at `/api/openapi.json` (Swagger UI at `/api/docs`, ReDoc at `/api/redoc`). |
| **Webhooks** | Outbound | State-changing writes emit through `publish_and_persist`; tenants subscribe to event types via the admin webhooks UI (`/admin/webhooks`). Used for downstream pipelines (DataHub, OpenMetadata) without exposing direct DB access. |

## Asset-kind × format matrix

The cells encode `R` (read / export), `W` (write / import), `RW` (round-trip), `—` (no first-class path through this format), or a footnoted asterisk for partial coverage.

| Asset kind | CSV | JSONL | Parquet | BagIt | JSON-LD | API |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| DataTable | W¹ | R² | canonical³ | count only⁴ | — | RW |
| Document | — | R² | — | count only⁴ | — | RW |
| DocumentWorkspace | — | R² | — | count only⁴ | (via publication) | RW |
| NetworkWorkspace / NetworkMapping | — | R² | — | count only⁴ | (via publication) | RW |
| SpreadsheetWorkspace | — | R² | — | count only⁴ | (via publication) | RW |
| Video / VideoWorkspace | — | R² | — | count only⁴ | — | RW |
| Transform | — | R² | — | count only⁴ | (via publication) | RW |
| PublishedDataset | — | R² | — | R⁴ | R | RW |
| Audit Log | — | R² | — | — | — | R |
| Billing Report | R⁵ | R² | — | — | — | R |

**Footnotes**

¹ **Datatable CSV / Excel import** — the Library first calls `POST /api/projects/{project_id}/files/upload`
(multipart), then `POST /api/projects/{project_id}/files/{file_id}/promote`. Schema is inferred through the same table
ingestion layer. CSV expects UTF-8 and falls back to chardet for non-UTF input; supported workbooks produce one Data
Table per worksheet. `POST /api/tables/upload` remains the direct integration endpoint.

² **JSON via API** — list endpoints return paginated JSON arrays. There is no newline-delimited bulk export surface today.

³ **Parquet** is internal-only but canonical for DataTable row snapshots. Each committed table transaction points at a Parquet object; `DataTable.live_transaction_id` identifies the current snapshot. There is no operator-facing "download as Parquet" endpoint today, so Parquet is not a published interchange format yet.

⁴ **BagIt bundle scope** — the `GET /api/projects/{project_id}/archive/bagit` endpoint includes `project.json`, optional `irb.json`, `manifest.json` asset counts, `publications/{id}.json`, `reports/{id}.json`, `reports/{id}.md`, and rendered DMP markdown. Asset bodies and lineage edges remain available through their API surfaces and asset lineage bundle endpoints.

⁵ **Billing report CSV** — `GET /api/admin/billing-reports?format=csv`. Admin-gated.

## Where operators trigger each path

| Path | UI surface | API |
|---|---|---|
| Generic file upload and automatic routing | Project → Library → "+" → "Upload files" | `POST /api/projects/{project_id}/files/upload`, then `POST /api/projects/{project_id}/files/{file_id}/promote` for recognized documents, spreadsheets, and videos |
| Datatable CSV / Excel direct integration | (programmatic) | `POST /api/tables/upload` |
| Video registration and playback | Library upload or File profile → "Create video from this file" → "Open workspace" | `POST /api/projects/{project_id}/files/{file_id}/promote`, then ranged `GET /api/projects/{project_id}/files/{file_id}/content` |
| Project BagIt archive | Admin → Project tools → "Download archive" | `GET /api/projects/{project_id}/archive/bagit` |
| Publication JSON-LD | Publication detail → "Citation" → "JSON-LD" | `GET /api/publications/{id}/jsonld` |
| OAI-PMH harvest | (programmatic) | `GET /api/oai?verb=ListRecords&...` |
| DataCite DOI mint | Admin → Publication → "Mint DOI" | `POST /api/publications/{publication_id}/doi` |
| Audit log review | Admin → Audit | `GET /api/admin/audit` (paginated JSON) |
| Webhook subscription | Admin → Webhooks | `POST /api/webhook-subscriptions` |
| OpenAPI spec | (programmatic) | `GET /api/openapi.json` or [`docs/openapi.json`](openapi.json) |

## Non-goals

A few formats Lodge intentionally does **not** support today:

- **SPSS .sav / Stata .dta** — handled by the institutional analytics layer downstream; Lodge exports CSV which those tools read.
- **DOCX / PDF round-trip** — documents ingest from connectors and render in the browser; full DOCX/PDF export is not currently a supported round-trip path.
The shape of "what Lodge speaks" is intentionally narrow + open-format. Do not claim a bulk export path here unless the implementation actually writes that artifact body in that format.

When a change adds a new format or widens an existing one, update this
page in the same change. The matrix is the operator's truth; drift
between code and matrix is a data-portability bug.
