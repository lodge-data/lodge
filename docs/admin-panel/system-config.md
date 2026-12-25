import VideoEmbed from '@site/src/components/VideoEmbed';

# System config

The Config page is the runtime configuration surface for model
selection, ingestion settings, managed transforms, search, email,
storage, snapshot backups, observability, scheduled tasks, and auth.
Changes made here are persisted to the database and take effect
without restarting containers except where the UI section explicitly
calls out a worker/API restart.

## Sections

The page renders one section per topical area; current sections include
**Resource limits**, **Active models**, **Ingestion**, **Managed transforms**, **Search**,
**Email**, **Object Storage**, **Snapshot Backups**, **Observability**,
**Scheduled Tasks**, and **Auth**. Select a section's tab. Ordinary settings
save individually; resource policies save with **Save limits**.

### Resource limits

Choose **Entire deployment** for the ceiling shared by all tenants,
**Tenant defaults** for inherited resource allowances, or **Default included AI**
for the monthly included AI budget and pause/customer-key behavior. Tenant
settings can override the defaults while remaining subject to deployment limits.
The editor shows inherited resource values and deployment prerequisites.

Allowances cover requests, worker time, CPU time, separate blob/warehouse and
tenant-attributed PostgreSQL storage, transfer, storage operations, external
provider requests, and collaboration. Accepted responses finish in full;
exhaustion gates the next request. No allowance
truncates inputs, context, or output. AI credentials are configured in **Tenant
Config**, not in the allowance form. See [resource accounting](../cost-controls.md)
for exact measurement boundaries, service prerequisites, and reconciliation.

The **Object Storage** section also exposes the older aggregate storage ceiling.
Clear that field to remove it after setting the new resource policy.

### Active models

<VideoEmbed src="fqtdi35a8BQ" title="How to choose the search model" caption="A short how-to video. The steps are written out here too." />

The most important settings for a working deployment:

| Setting | What it controls | How to change it |
|---|---|---|
| **Agent model** | The LLM the research agent, entity extractor, and dedup agent use. Should support tool/function calling. | Click **edit**, pick from enabled models. |
| **Embedding model** | The model used to vectorize document chunks for semantic search. | Click **edit**, pick from enabled embedding-capable models. |
| **Embedding dimensions** | Vector size. Must match the embedding model's output. `text-embedding-3-small` = 1536, `text-embedding-3-large` = 3072. | Click **edit**, enter the number. |

**Changing the embedding model or dimensions after ingestion**:
All existing vectors were computed with the old model/dimensions.
Switching to a different model means new chunks will have
incompatible vectors — semantic search will return poor results
until you re-ingest everything. Only change this before the first
ingestion, or be prepared to purge and re-sync all connectors.

### Ingestion

Settings that control the ingestion pipeline behavior:

- **Auto-extract entities**: Whether entity extraction runs
  automatically after each connector sync. When off, operators
  must trigger extraction manually from the Pipelines page.
- **Chunk size / overlap / max tokens per chunk**: Tuning for the
  document chunker. Defaults work for most deployments.
- **Embedding batch size**: How many chunks to embed in one
  provider call. Raise for throughput, lower if you hit
  rate limits.

### Managed Transforms

Managed transform settings hold server-level credentials and endpoints
used by provider-backed transforms. Public-web discovery defaults to a
keyless DDGS provider; operators may instead configure a SearXNG instance.
Agent news searches use the Google News and Bing News feeds, which need no
key. An organization can bring its own Exa API key by storing it as the
`web_search.exa_api_key` tenant secret; Lodge never pays for that search.
Codex is not a web-search option. Before upgrading a deployment whose
`web_search_default_provider` is `codex`, change it to `ddgs` or `searxng`
in Config and update saved pipeline provider selections. AI agent transforms use the active
agent model/API settings configured above.

Geocoding provider selection is deployment configuration, not a runtime admin
setting. Azure deployments set `LODGE_GEOCODE_DEFAULT_PROVIDER=azure_maps` and
the non-secret Maps account client ID. The service always calls Microsoft's
Atlas endpoint with Microsoft Entra authentication. Successful results are
cached for 365 days and no-match results for 30 days by default; adjust the two
`LODGE_GEOCODE_CACHE_*_TTL_DAYS` values when a deployment's retention policy
requires shorter storage.

### Search, Email, Object Storage, Snapshot Backups, Observability, Scheduled Tasks

These sections cover OpenSearch endpoints, SMTP credentials, S3 /
local storage backends, pg_dump snapshot backup storage (local, S3, or
Azure Blob), PITR drill
command settings, OpenTelemetry/Sentry configuration, and the global
scheduled-task enable switch. Per-task cadence, pause/resume, manual
run, progress, and cancellation belong to `/admin/scheduled-tasks`, not
the Config page.

### Auth

Auth settings cover runtime-editable OIDC, SAML, session timeout, and
SCIM provisioning controls. Authentication also has a dedicated
operator page for the same controls; use that page for SSO-specific
flows and Config when reviewing the merged runtime setting set.

## Precedence

Settings have two layers:

1. **`.env` file** — loaded at container startup. Base values for
   everything. Change requires a container restart.
2. **Database overrides** — set via the Config page or the
   `/api/admin/config` API. Takes precedence over `.env` values
   at runtime.

The Config page shows the effective (merged) value. If a setting
was overridden via the database, the original `.env` value is
still there — deleting the database override reverts to it.
