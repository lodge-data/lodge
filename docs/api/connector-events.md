# Connector event ingestion

Enable `webhook_enabled` on the connection and configure the provider's signing
secret: `webhook_signing_secret` in the connector's credentials for Paperless
Parts and Epicor, the Connect key pasted into the DocuSign connection's
Finish setup panel, and the connection's API key for Dropbox Sign. Snapshot API
credentials remain required for connection checks and manual/scheduled
reconciliation. Webhooks are disabled by default and supported
only for Main-owned connectors. The destination is:

`POST https://YOUR_LODGE_HOST/api/connectors/CONNECTOR_ID/webhook`

## Paperless Parts native webhooks

In Paperless Parts, open **Settings → Integration Manager → Configure →
Connectivity → Create Webhook**. Enter the destination and select events such
as `order.created`, `order.status_changed`, `quote.sent`, and
`quote.status_changed`. Copy that webhook's hexadecimal signing secret into
Lodge's `webhook_signing_secret`; the REST API token is a different credential.

Lodge verifies `Paperless-Parts-Signature: t=UNIX_SECONDS,v1=HEX_HMAC` using the
vendor's HMAC-SHA256 protocol and hex-decoded key. The signed message is the
timestamp, a period, and the JSON body. Lodge accepts the exact transmitted JSON
and the vendor reference signer's `json.dumps(payload)` serialization. Duplicate
JSON keys and non-finite numbers are rejected. Signatures outside a five-minute
clock window are rejected; keep sender and receiver clocks synchronized.

## Epicor event bridge

Epicor Functions can run from BPM directives and application events. A customer
administrator must configure a Function/BPM or integration middleware to POST
committed production events to Lodge. This is a Lodge-defined bridge protocol,
not an assertion that every Epicor installation has a native webhook feed.
It does not require opening the ERP's inbound API to the internet; the bridge
makes an outbound HTTPS request to Lodge.

Generate a dedicated hex signing secret with `openssl rand -hex 32`, store it
securely on both sides, and send `Lodge-Event-Signature` using the same
`timestamp.body` HMAC-SHA256 protocol. The JSON envelope requires a non-empty
`type` and a `data` object; include a stable `event_id`, a `created` timestamp,
source record keys and version, and the full changed values in that object.
Use source-defined event names and fields. Retried deliveries must keep the same
body and use a fresh signature. The sender must durably retry failures and must
not publish changes before the ERP transaction commits.

## DocuSign Connect

Configure a Connect custom configuration with the JSON (SIM) format and
**Include HMAC Signature**, then paste the account's Connect HMAC keys into the
connection's Finish setup panel. Lodge accepts a
delivery when any `X-DocuSign-Signature-N` header equals the base64
HMAC-SHA256 of the exact body under any stored key. The event identity is the
hash of the event without `retryCount`, so Connect's redeliveries are stored
once. The DocuSign connector guide covers Connect setup.

## Dropbox Sign callbacks

Set the account callback URL to the destination above. Dropbox Sign posts each
event as a form field named `json`. Lodge recomputes `event_hash` as the hex
HMAC-SHA256 of `event_time` followed by `event_type`, keyed by the connection's
API key, and answers `200 Hello API Event Received`, the acknowledgement
Dropbox Sign requires. Dropbox Sign retries over hours, so no clock window
applies. The event identity is the hash of the complete event. The Dropbox
Sign connector guide covers callback setup.

## Delivery and processing

For DocuSign and Dropbox Sign, the events table holds the event, the request it
names, its provider timestamp, `received_at`, and `source_payload`. The job then
rereads each named envelope or signature request from the provider and upserts
the provider's current record, so tables never take an event's claim on trust.

Paperless Parts and Epicor paths retain **event history in a separate governed events DataTable**,
keyed by the hash of the complete semantic payload. Columns include `event_id`,
`event_type`, `event_created`, `received_at`, `data`, and `source_payload` (the
complete original JSON body). The inbox also retains the exact body. No source
fields are dropped. An event does not overwrite the orders, quotes, or BAQ
snapshot tables. Map event data through normal table-to-ontology pipelines;
use explicit source versions/timestamps when deriving current state from
out-of-order events. Keep scheduled snapshots for reconciliation and recovery
of changes the provider never delivered.

The endpoint authenticates the configured connector, enforces its background
credential and project policies, and commits the receipt before returning
`202 {"event_id": "...", "status": "accepted"}` (Dropbox Sign receives its
required plain-text acknowledgement instead). This acknowledges durable
receipt, not completed mapping. Duplicate payloads return the same receipt ID.
Payloads larger than 4 MiB return 413 without truncation; malformed or unauthenticated
requests return 401 and project-policy denials return 403.

Worker dispatch begins immediately after receipt. Events arriving during another
sync, or before a process/broker outage, remain durable. The scheduler recovers
unassigned receipts on its normal 60-second tick; committed but unqueued jobs use
the existing connector job recovery path. Up to 500 events share one job. Jobs
appear in connector sync history with progress, retry/resume, and cancellation.
Failed or cancelled assigned events are retained for that job's operator retry;
they are not silently acknowledged or repeatedly resubmitted as new jobs.
Table writes are keyed upserts, so replay after a crash does not duplicate rows.
A receipt is marked processed only after the governed table writes complete.
Downstream mapping remains asynchronous; this is not a hard latency guarantee.

References: [Paperless Parts Streaming API](https://help.paperlessparts.com/s/article/paperless-parts-streaming-api),
[Epicor Functions](https://www.epicor.com/en/products/enterprise-resource-planning-erp/kinetic/tools-and-technology/epicor-functions/).
