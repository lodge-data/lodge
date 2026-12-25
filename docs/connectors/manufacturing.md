# Epicor Kinetic, ERPNext and Paperless Parts

These connectors import manufacturing source records as governed
DataTables. Use the normal table-to-ontology mapping and pipeline workflows;
no connector here installs customer-specific ontology types or a scheduler.

## Epicor Kinetic

Select **Epicor Kinetic** (`epicor`) and configure one saved Business Activity
Query (BAQ) per connector. Create multiple connectors for different datasets.

- `baq_url`: the complete REST v2 OData data endpoint, for example
  `https://erp.example.com/Kinetic/api/v2/odata/COMPANY/BaqSvc/Production/Data`.
  The URL includes the company and query scope. Query parameters, credentials
  embedded in URLs, and redirects are rejected.
- `primary_keys`: exact result column names that jointly identify one row.
  Include operation, assembly, batch, or site identifiers when necessary;
  a job number alone may not be unique. Null or missing key values fail the sync.
- `page_size`: requested records per page, from 1 to 1000, default 500.
- `authentication`: `basic` (username and password) or `bearer` (access token).
  Both require an API key. Lodge does not obtain or refresh Epicor bearer tokens;
  expired credentials must be replaced through connector settings.

Use an integration account restricted to the selected BAQ. Reading requires a BAQ
that runs without mandatory parameters and supports ordering by the configured key
columns. The row-update action requires an updatable BAQ and all configured row keys.
Paperless Parts supports a separate action to change the status of a selected quote revision.

The endpoint must resolve to public addresses and be directly reachable over
HTTPS from the Lodge worker. Private/VPN-only installations are not supported
by this connector's current egress policy. Do not bypass that guard or expose
an internal ERP merely to test the connector.

The connector follows same-endpoint OData continuation URLs or uses `$skip`
and `$top`, ordered by the configured keys. A server-imposed shorter page does
not end the scan: offset reads continue until an empty page. Repeated pages,
invalid responses, and safety limits fail explicitly instead of reporting a
truncated dataset as complete. A scan is not an atomic snapshot of a changing
ERP; use a stable BAQ result when snapshot consistency is required.

## ERPNext

Select **ERPNext** (`erpnext`) to read any record type on an ERPNext site and write
reviewed changes back.

- `site_url`: the address of the site, for example `https://yourcompany.erpnext.com`,
  with nothing after it. It must be reachable from the internet over HTTPS.
- `record_types`: ERPNext record type names. Each becomes its own table. For the
  lines inside a document, write both names: `Purchase Order > Purchase Order Item`.
  Custom types work the same way.
- API key and API secret: from a dedicated ERPNext user (User, Settings, API Access,
  Generate Keys). Lodge sees and changes only what that user's roles allow.

Rows are keyed by ERPNext's record ID (`name`). Each sync rereads the chosen types,
following record IDs in order, so a record added during a sync cannot hide another.
Cancelled documents stay, with `docstatus` 2. A record deleted in ERPNext keeps its
last synced row.

An edit in Lodge can set any field ERPNext lets the user change. Lodge reads the
document again before saving and sends back the time it was last changed, so an edit
is refused if someone changed the same field in ERPNext since the last sync. A line
is saved as part of its document, with every other line unchanged. Times are saved
as the clock time shown in ERPNext, so a time with a UTC offset is refused. ERPNext's own
rules still apply: a submitted order only accepts the fields ERPNext allows after
submission, and its refusal message is shown. Lodge writes only to
the record types listed on the connection, and never cancels or deletes a record.

Submitting is its own permission, because it posts stock and accounting entries. It
takes the ID of a draft, or the values of a new record.

A new record is saved first and submitted second. If ERPNext refuses to submit it, the
draft stays in ERPNext and the write names it, so it is never created twice. If ERPNext
saves a record but does not change a field, the write is reported as failed with that
field named.

## Paperless Parts

Select **Paperless Parts** (`paperless_parts`), enter the account's API token,
and select `orders`, `quotes`, or both. The fixed API origin is
`https://api.paperlessparts.com/v1`; authentication uses `API-Token`.

The connector reads `/orders/public/new` and `/quotes/public/new` to enumerate
available orders and sent quote revisions, then retrieves each full detail
record. It does not ingest unsent drafts or download attachment binaries.
Attachment references and all nested item/component fields returned in the
detail response are retained. Orders use their number as the key. Quotes use
`_lodge_quote_key`, an encoded number/revision pair, including null revisions.

The new-record indexes do not describe edits to existing records. Each refresh
therefore rereads all available details, including older records. This costs
one detail request per indexed record; set the refresh interval to suit account
size and vendor limits. Paperless Parts provides quote/order context, not a
live fabrication or paint-line readiness feed.

## Signed event ingestion

Enable `webhook_enabled` and configure `webhook_signing_secret` to receive
Paperless Parts native webhooks or a customer-configured Epicor event bridge.
See [connector event ingestion](../api/connector-events.md) for the complete
setup, signing protocol, durable receipt, recovery, and cancellation behavior.
Events are stored in their own governed events table; snapshot tables continue
to use manual/scheduled reconciliation.

## Refresh, reliability, and evidence

- Epicor and Paperless Parts support manual and scheduled full reads with keyed upserts;
  signed webhooks add event-driven ingestion without a snapshot scan. Epicor suggests
  five-minute scheduling (minimum one minute); Paperless Parts suggests hourly
  scheduling (minimum five minutes). These are configuration cadences, not
  end-to-end latency guarantees.
- Nested objects and arrays are stored as complete JSON strings. The additional
  `_lodge_source_json` column preserves the complete record before tabular type
  inference. Reserved-field collisions fail rather than overwrite source data.
- Writes use the existing connector-owned, tenant/project-scoped table
  transaction and provenance path, flushing at 500 records or 4 MiB of source
  JSON (a single record is never split). Previously
  committed batches remain on interruption; the sync is failed or cancelled,
  not marked complete. Retries replay from the start and upsert stable keys.
- Missing records are retained, not treated as deletions. A retained row is not
  proof that a job is still open or a part is currently ready. Preserve explicit
  source statuses and inspect the last successful sync before operational use.
- HTTP 429 and server failures enter the existing worker retry flow, preserving
  `Retry-After`. Authentication failures require credential repair. Cancellation
  is checked between requests and batches; an in-flight request has a 30-second
  timeout. Response bodies over 32 MiB fail explicitly without ingesting a
  truncated page. Previews show up to five complete records per stream and do
  not write tables.
- Verification uses provider-shaped fixtures and real Lodge table transactions.
  No customer Epicor installation or Paperless Parts account was available for
  live-provider validation. Confirm the Epicor version, URL, keys, permissions,
  source field meanings, and observed refresh latency during onboarding.

References: [Epicor REST API](https://www.epicor.com/en-us/products/enterprise-resource-planning-erp/kinetic/tools-and-technology/open-rest-api/),
[Epicor BAQs](https://www.epicor.com/en-us/products/enterprise-resource-planning-erp/kinetic/tools-and-technology/business-activity-queries/),
[Paperless Parts v1 OpenAPI](https://docs.paperlessparts.com/openapi.yaml),
[Paperless Parts Streaming API](https://help.paperlessparts.com/s/article/paperless-parts-streaming-api),
[Epicor Functions](https://www.epicor.com/en/products/enterprise-resource-planning-erp/kinetic/tools-and-technology/epicor-functions/).
