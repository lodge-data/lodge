# Connectors

See the [capability audit](capability-audit.md) for supported read and write operations and enterprise database setup.


- [HTTP Dataset](http-dataset.md)

A **connector** is a configured link between Lodge and a data
source. During a sync run, Lodge pulls records from the source,
routes them through the ingestion pipeline, and stores them in the
project as documents, DataTables, network mappings, chunks, vectors, or
other durable assets depending on the connector's output kind and the
project's enabled processing.

This directory has one setup guide per supported connector type.
Every guide covers the three things operators actually need:

1. **What you need before you start** — prerequisites on the source
   side (accounts, projects, scopes, IAM roles).
2. **Connecting an account** — the source’s sign-in or credential
   console or admin panel, with links to the provider's own docs
   since their UIs change frequently.
3. **Configuring the connector in Lodge** — which fields to
   fill in on the Add Connector dialog and what each one means.

Accounts connect through the shared walkthrough: sign in, choose sources, review
access, and connect. See [account ownership, sharing, and permissions](account-access.md).
OAuth app registration is handled by Lodge operators; organization-owned apps
remain available through [OAuth app administration](oauth-apps.md).

## Connections and pipelines

A connection is a sign-in and the people allowed to use it. It has no schedule
and never syncs on its own. Data comes in only when a pipeline that uses the
connection runs: add a connector step that names the connection to any number
of pipelines, and each pipeline decides when it runs.

- **Run on a schedule**: give the pipeline an interval or cron start. While a
  connection synced by a step that start runs keeps failing, the next start
  waits with exponential backoff (capped at a day), or until the time the
  provider asked to retry after. A failing connection only another start's
  steps sync does not hold it back. A connection in a terminal error is
  skipped until it is fixed.
- **Run after another pipeline syncs the connection**: give it an
  "after sync" (`connector_completion`) start for that connection.
- **Run when the connection receives webhook events**: give a pipeline whose
  connector step uses the connection a `connector_event` start. Each batch of
  received events starts one run of that pipeline; the run claims the batch
  when it is created and its connector step reads exactly those events. Events
  a sync does not process (it failed, was cancelled or was resumed) return to
  the connection's inbox for the next run, and so do the events of a run that
  ends without its own sync reading them (it was cancelled or failed first, or
  it followed a sync that was already running). When several pipelines listen, the
  oldest listening start reads them; other pipelines react with an "after sync"
  start.
- **Nothing listens, or the listener is paused**: received events stay stored,
  unread. The connection's page and its API read (`waiting_events`,
  `waiting_reason`, `waiting_pipeline_id`) say how many wait and why, and offer
  **Create a pipeline for this connection**, which creates an ordinary pipeline
  with the connection's sync step and the right start (`connector_event` for a
  webhook source, a live `stream` for a live source such as Machine telemetry)
  in the Library folder you choose. No connection creates a pipeline on its own.
- **Run now**: start a run of the pipeline. A failed sync is resumed with
  `POST /api/jobs/{job_id}/resume`, which reruns the same pipeline from the same
  step.

Saving a pipeline checks that its owner may use every connection its enabled
connector steps name; runs act on the owner's authority. A connection's page
lists the pipelines that use it.

On a project branch, mapping steps replay the complete current table for static
ontology mappings without advancing the live pipeline's cursor. Incremental
observation mappings run on Main; branch runs reject them explicitly.

Purging a connection's data (`POST /api/connectors/{connector_id}/purge-data`)
only deletes what it brought in. Run a pipeline that uses it to load the data
again.

## Available connector types

| Type | Auth | State model | When to use it |
|---|---|---|---|
| [Airtable](airtable.md) | Personal Access Token | External document sync | Bring Airtable base/table metadata into the document corpus |
| [Asana](collaboration.md#asana) | Personal Access Token | Full paginated upsert | Import project tasks, subtasks, and task stories, and create and update approved tasks and comments |
| [arXiv](arxiv.md) | None | External document sync | Ingest bounded arXiv paper searches as PDF documents |
| [Bluesky](bluesky.md) | None | Internal cursor | Materialize author feed posts as DataTable rows, keyed by handle and post URI |
| [ClinicalTrials.gov](clinicaltrials-gov.md) | None | Internal cursor | Pull bounded clinical trial study searches into normalized DataTables |
| [Coinbase Market Data](coinbase-market-data.md) | None | Internal cursor/live capture | Capture public Coinbase WebSocket market data into DataTables |
| [CoinGecko](coingecko.md) | None | Internal cursor | Poll crypto market-chart observations into DataTables |
| [College sports data](college-sports-data.md) | Bearer API key | Internal (DataTable snapshots) | Materialize CFBD and CBBD teams, games, ratings, stats, and recruiting datasets |
| [CourtListener RECAP](courtlistener-recap.md) | Bearer API token | Internal cursor | Ingest PACER/RECAP legal documents from the CourtListener REST API |
| [Databricks SQL](databricks.md) | Personal access token | Full paginated upsert | Read one table through a SQL warehouse and insert rows |
| [DocuSign](docusign.md) | OAuth2 plus Connect HMAC | Internal cursor plus signed events | Track envelopes and recipients, keep signed PDFs, and send or void envelopes from templates |
| [Dropbox Sign](dropbox-sign.md) | API key | Full paginated upsert plus signed events | Track signature requests and signers, keep signed PDFs, and send or cancel requests from templates |
| [ESPN](espn.md) | None | Internal snapshot (upsert by game, play and stat) | Load whole seasons (every team, conference, roster and game) or chosen games, with play-by-play, player box scores and win probability, for ESPN basketball, football, baseball, hockey and soccer leagues |
| [Epicor Kinetic](manufacturing.md#epicor-kinetic) | API key plus Basic or Bearer | Full read plus signed events | Read production BAQs and receive events from a configured Epicor bridge |
| [ERPNext](manufacturing.md#erpnext) | API key and secret | Full paginated upsert | Read any ERPNext record type, and create, update or submit approved records |
| [Paperless Parts](manufacturing.md#paperless-parts) | API token | Full read plus native webhooks | Import orders/quotes and receive signed provider events |
| [Firecrawl](firecrawl.md) | Bearer API key | Internal durable batch cursor | Scrape, crawl, search, map, or schema-extract a URL list/DataTable column into validated DataTables; works with SaaS or self-hosted |
| [FRED](fred.md) | Bearer API key | Internal cursor | Pull St. Louis Fed economic time series observations into DataTables |
| [GDELT](gdelt.md) | None | Internal cursor | Materialize GDELT DOC API query results into article DataTables |
| [GitHub](github.md) | GitHub App OAuth | Internal cursor | Pull issues and pull requests from configured GitHub repositories into DataTables |
| [Gmail](gmail.md) | OAuth2 | Full mailbox read, documents plus upsert by message | Ingest every matching thread as a document and every message as a row of the Gmail messages table |
| [Google BigQuery](bigquery.md) | Google OAuth access token | Full paginated upsert | Read one BigQuery table and insert rows |
| [Google Workspace directory](google-directory.md) | Google OAuth, optional mailbox alias grant | Full versioned snapshots | Import staff identities for ontology mapping |
| [Google Calendar](google-calendar.md) | OAuth2 | Internal sync token per calendar | Read events from chosen calendars and create, update, or cancel events |
| [Google Drive](google-drive.md) | OAuth2 | External file sync | Sync documents, spreadsheets, and media from a Google Drive folder or shared drive, and append, update, and move approved Google Sheets rows |
| [Hacker News](hackernews.md) | None | Internal snapshot | Materialize HN ranking lists (top, new, best, ask, show, job) into DataTables |
| [HubSpot](hubspot.md) | OAuth2 or Service Key (`pat-...`) | Full paginated upsert | Read contacts, companies, deals, notes, and owners; create or update approved CRM records |
| [Hyperliquid Market Data](hyperliquid-market-data.md) | None | Internal cursor/live capture | Capture public Hyperliquid market data into DataTables |
| [HTTP Dataset](http-dataset.md) | Optional header/query auth | Internal durable page cursor | Import one-request, paginated, or dated-file tabular HTTP datasets with resumable page commits |
| [iCloud Contacts](icloud-contacts.md) | Apple Account app-specific password | Internal snapshot | Materialize iCloud contacts as people rows for network pipelines |
| [Jira Cloud](collaboration.md#jira-cloud) | Email and API token | Full paginated upsert | Import selected projects' issues and complete visible comments |
| [Lodge Project Assets](lodge-project-assets.md) | Lodge session/API context | Internal snapshot | Materialize Lodge project asset metadata into DataTables |
| [Lodge Project Operations](lodge-project-operations.md) | Lodge session/API context | Internal snapshot | Materialize project operation rows for monitoring and automation |
| [Machine telemetry](machine-telemetry.md) | Gateway token, or broker username and password | Live append | Receive plant machine and MES messages over HTTPS or MQTT |
| [Managed MySQL](managed-mysql.md) | Database user and password | Full paginated upsert | Read one MySQL table on RDS, Azure Database or Cloud SQL, and insert rows |
| [Meta Ads](meta-ads.md) | System user access token | Full paginated upsert | Read campaigns, ad sets, ads and daily performance, and create or update them |
| [National Weather Service](nws.md) | None | Internal cursor | Active alerts and zone polygons as DataTables for a situational map |
| [NetSuite](netsuite.md) | OAuth bearer token | Full paginated upsert | Read purchase orders, create them, and change their memos |
| [Notion](notion.md) | OAuth2 | External document sync | Ingest shared Notion pages and databases as documents |
| [OneDrive](onedrive.md) | OAuth2 | External file sync | Sync documents, spreadsheets, and media from Microsoft 365 / OneDrive |
| [OpenAlex](openalex.md) | None | Bounded document + optional table sync | Ingest works as documents and optionally materialize scholarly tables/network mappings |
| [openFDA](openfda.md) | None (optional API key) | Internal snapshot | Materialize FDA drug safety and regulatory data (FAERS, labels, DrugsFDA) into DataTables |
| [Oracle Fusion Cloud ERP](oracle-fusion.md) | OAuth bearer token | Full paginated upsert | Read and create purchase requisition headers |
| [PostgreSQL](managed-postgres.md) | Database user and password | Full paginated upsert | Read one PostgreSQL table over verified TLS and insert rows |
| [Postgres (read-only)](postgres.md) | Username + password | Internal (per-stream cursor) | Mirror rows from specific tables in an external Postgres database |
| [Quo](quo.md) | API key | Full paginated upsert | Import Quo activity and send texts or update contacts, tasks, and conversations |
| [QuickBooks Online](quickbooks.md) | OAuth2 | Full paginated upsert | Read company records and create or update approved accounting records |
| [SysML v2 Model](sysml-v2.md) | Optional bearer token | Internal cursor | Ingest SysML v2 engineering models from an API server or uploaded JSON export as element and relationship tables with provenance |
| [Reddit](reddit.md) | None | Internal snapshot | Poll subreddit ranking lists into DataTables |
| [RSS / Atom](rss-atom.md) | None | Internal cursor | Poll public RSS 2.0 / Atom 1.0 feeds and materialize entries into DataTables |
| [Amazon S3](s3.md) | AWS access key | External file listing | Ingest files from a bucket or prefix through the file-source pipeline |
| [Amazon DynamoDB](dynamodb.md) | AWS access key | Full paginated upsert | Read the items in one DynamoDB table and add new items |
| [Amazon Redshift](redshift.md) | Database user and password | Full paginated upsert | Read one Redshift table and insert rows |
| [Azure Blob Storage](azure-blob.md) | Azure identity, SAS, or connection string | External file listing | Ingest files from a container or prefix with paged enumeration |
| [Azure Cosmos DB for NoSQL](cosmos-db.md) | Account key | Full paginated upsert | Read the documents in one container and create items |
| [Azure SQL Database](azure-sql.md) | Database user and password | Full paginated upsert | Read one Azure SQL table and insert rows |
| [Salesforce](salesforce.md) | OAuth bearer token | Full paginated upsert | Read cases and create new ones |
| [Salesloft](salesloft.md) | OAuth2 | Full upsert via `updated_at` cursor | Read people, accounts, cadences, memberships, and activity; create or update people and add or remove people from cadences |
| [SAP S/4HANA Cloud](sap-s4hana.md) | Bearer token | Full paginated upsert | Read purchase order headers and create purchase orders |
| [SEC EDGAR](sec-edgar.md) | None | Internal cursor | Pull recent SEC EDGAR filing indexes by CIK into DataTables |
| [ServiceNow](servicenow.md) | OAuth bearer token | Full paginated upsert | Read incidents and create new ones |
| [Slack](collaboration.md#slack) | User or bot OAuth token | Full paginated upsert | Import selected channels' messages and thread replies, and send and edit approved messages with a bot token |
| [Snowflake](snowflake.md) | OAuth access token | Full paginated upsert | Read one Snowflake table and insert rows |
| [Twilio SMS](twilio.md) | Account SID and auth token | Full read plus signed callbacks | Text people from your own Twilio account and read replies, delivery status, and STOP requests |
| [Lodge texting](twilio.md#connect-lodge-texting) | None (Lodge-managed) | Full read plus signed callbacks | Text from the number Lodge set up for your organization; Lodge pays for the messages |
| [USGS Earthquakes](usgs-earthquakes.md) | None | Rolling snapshot | Materialize public earthquake feeds for maps and live-ish pipeline tests |
| [Web Pages](web-pages.md) | Optional Firecrawl API key | Internal durable batch cursor | Fetch a URL list or DataTable column through fast native HTTP with automatic browser fallback |
| [WhatsApp Business](whatsapp.md) | Meta System User token and app secret | Full read plus signed callbacks | Reply to people and send approved template messages from your WhatsApp Business number, and read incoming messages, delivery updates, and STOP requests |
| [Wikidata](wikidata.md) | None | Internal snapshot | Run an operator-supplied SPARQL SELECT query against Wikidata and materialize results as a DataTable |
| [Wix Stores](wix.md) | API key | Full paginated upsert | Read orders, products, inventory and coupons, and write approved changes |
| [Workday](workday.md) | Access token | Full paginated upsert | Read and update one single-instance custom object for chosen records |
| [Yahoo Finance](yahoo-finance.md) | None | Internal cursor | Poll public chart bars into ticker DataTables |
| [Yahoo Finance Live Market Data](yahoo-finance-live-market-data.md) | None | Internal cursor/live capture | Capture current quote-style market rows for configured symbols |
| [ZoomInfo](zoominfo.md) | Username plus password, or client ID plus private key | Full read of saved searches | Run saved contact and company searches into tables (free), and enrich chosen contacts with approved, limited credit spend |

**External-state** connectors (file/document sources) sync the source's
listing every time and rely on stored Documents, FileAssets, and provider
IDs to decide which records actually need re-ingestion. **Internal-state**
connectors (Postgres and most API table sources) persist stream-level
state in the `connector_stream_states` table; cursored streams fetch
only new records.

Connector writes to an existing DataTable are non-destructive by default.
Sources with a stable provider key upsert matching records and add unseen
records; records absent from a later response remain in the table. Replaying
the same source page is a no-op. Append-only streams add immutable
observations. A connector may not replace an existing table merely because
its preferred storage format changed, and a cancelled run leaves the last
committed complete state readable. Dataset replacement is an explicit table
operation, not a connector sync mode.

The difference matters operationally because external-state syncs
can be safely re-run without re-ingesting unchanged data, while
cursored internal-state syncs skip anything older than their cursor — to
backfill you have to reset the stream state (see the per-connector
guide's troubleshooting section).

## Sync controls

Connector syncs expose live progress in the admin panel, including completed
page counts for model-backed PDF extraction, and can be stopped by an operator.
A stopped sync records `cancelled` and exits at the next file, page, external
call, or record boundary. Re-running an external-state connector resumes valid
page checkpoints and retries documents left in `pending` or `failed` state.
When an upstream provider returns HTTP 429, the active run shows the provider,
endpoint, retry attempt, and wait state in the pipeline inspector and activity
log while Lodge waits or schedules the next attempt.

A source that issues several requests per run paces them to the provider's
published rate (GDELT allows one DOC API request every five seconds), and a
run whose every request was refused is recorded as a failure with the
`rate_limited` kind rather than as an empty success. A run that asked and was
told there is nothing new is still a success: nothing new is not nothing
fetched. This distinction is what keeps a throttled connector from reading as
healthy while the layer it feeds silently goes stale.

## Adding a connector

Choose **Add connector** and select a source from the searchable library. The
shared walkthrough asks for the minimum required information, keeps advanced
settings collapsed, and ends with an access review.

- Google Drive, Gmail, OneDrive, Notion, QuickBooks Online, Airtable, and GitHub
  use provider sign-in. Users choose available resources by name where the
  provider supports listing; Notion pages and QuickBooks companies are selected
  during provider consent.
- Other authenticated sources offer an existing authorized account or the
  credentials required by that service. Database endpoints and services without
  delegated sign-in still need their native connection details.
- Public sources need only a source selection.

**Manage connected accounts** lets owners reduce access or disconnect. Tenant
administrators set organization limits. See [account access](account-access.md).
Once connected, the normal preview, manual sync, ingest, and scheduling controls
remain available. Unattended runs require background access on the account.

## Writing records back

Some connectors also write. Their connection appears in **Write to a connected
app**, both as an object action's execution target and as a pipeline step: choose
the connection, a record type the app can write, and the operation. Writes are
reviewed by default, re-check project policy immediately before the provider call,
and are replay-safe: a retried or repeated write with the same record key returns
the stored provider response instead of writing twice. Writable today: QuickBooks
Online accounting records, Slack messages, Asana tasks and comments, and Google
Sheets rows (through the Google Drive connection), Quo texts, contacts, tasks and
conversation status, text messages (Twilio SMS, Lodge texting), and WhatsApp replies
and template messages. The database, ERP, Salesforce, ServiceNow, Workday, Meta Ads
and Wix Stores guides list what each of those can write. For apps whose records have
named fields (Slack, Asana, Sheets), an action fills each field from its inputs
with `{{input}}`, so an automation can write a record built from the object it
fired on. The record types each connector can write, with their fields, are listed
in `write_record_types` on `GET /api/connectors/types`. To add writes to a connector,
see [writing back to the provider](authoring.md#writing-back-to-the-provider).

Edits made in Lodge to values a connection synced are written back to the source
cell they came from, through the same writers, so the next sync keeps them. A
connector supports this when it can address one synced record for an update; see
[Source write-back](../source-writeback.md) for the connectors, the per-mapping
conflict policy, and what happens when a value cannot be written.

## Connector authoring contract

Every registered connector must expose at least one normal operating
surface in the admin panel:

- editable configuration fields in `ConfigSpec.config_schema`; or
- a concrete sync preview that returns file, dataset, or record samples.

Credentials alone do not count. A connector that only accepts a token
and then shows no settings and no useful preview feels broken after
creation, so the registry unit tests fail that shape. Add at least one
configuration field or implement `preview_sync` before registering a
new source.

## General troubleshooting

Per-connector troubleshooting lives in each guide. A few failure
modes apply to every connector type and are worth knowing:

- **`credentials_corrupted`** — The encrypted credentials blob
  can't be decrypted. Usually means the `LODGE_SECRET_KEY`
  changed after the connector was created. Re-create the connector
  from scratch — the old credentials are unrecoverable.

- **`unknown_connector_type`** — The connector row references a
  `connector_type` that isn't registered in the backend. Happens
  during downgrades or when a custom source was removed. Either
  restore the missing source module or delete the connector and
  re-create it with a supported type.

- **`not_implemented`** — No supported implementation is registered
  for this connector type. This should never happen in shipped
  releases; if you see it, report it as a bug.

- **`resource_exhausted`** — The Lodge host ran out of a local resource such
  as disk space, memory, or file descriptors. Restore capacity, then restart
  the sync.

- **`runtime_environment`** — A required local runtime file, such as the TLS
  certificate bundle, is missing. Repair or rebuild the backend runtime, then
  restart the sync.

For transient errors (`network`, `rate_limited`, `upstream_5xx`)
the worker automatically retries with exponential backoff and
marks the connection `error` after 5 consecutive failures. That error
does not hold the connection: its pipelines keep starting syncs on their
own schedules, and the first sync that succeeds returns it to `active`.
Google reports quota limits as HTTP 403; a 403 that names a quota or rate
limit reason is `rate_limited`, not `permission_drift`. You
can watch the retry state on the connector row in Pipelines — the `Last error`
timestamp and the consecutive-failure counter both refresh on each
attempt. Retry state is durable: if a worker or broker restarts while a delayed
retry is waiting, the scheduler re-dispatches the missed attempt. A worker
restart can also resume the current claimed token. The scheduler recovers a
claim when the broker dead-letters the exact current-token message. It also
recovers a claim with no durable progress for 15 minutes when the connector
lock is missing or still names that same job; a missing lock must be atomically
reacquired. Rotated recovery tokens make older messages no-ops.

For the full list of error kinds and what they mean, see the
`ConnectorErrorKind` enum in
[`backend/core/connectors/sources/errors.py`](../../backend/core/connectors/sources/errors.py).
