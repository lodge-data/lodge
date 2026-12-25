import VideoEmbed from '@site/src/components/VideoEmbed';

# Audit log and streaming

## Audit Log

<VideoEmbed src="n34ZaWaH4JI" title="How to check what changed in a project" caption="A short how-to video. The steps are written out here too." />

The Audit Log page shows a filterable, paginated log of every
significant action in the deployment: logins, connector syncs,
data deletions, admin actions, and configuration changes.

### Filters

| Filter | Options |
|---|---|
| **Event** | All events, or filter by event type (login.success, connector.sync, document.delete, etc.) |
| **Outcome** | All outcomes, `success`, `failure` |
| **Since / Until** | Date range filter |

### Columns

| Column | Description |
|---|---|
| When | Timestamp of the event |
| Actor | Email of the user or `(system)` for automated events |
| Event | Event type + outcome badge |
| Target | The object the action was performed on (e.g. a connector ID) |
| IP | Client IP address |
| Details | Click to expand the JSON payload with full event metadata |

### Retention

Audit log entries are kept indefinitely in the current release —
there is no automatic purge job for the `audit_log` table. The
`retention_purge_daily` scheduled task only operates on
soft-deleted documents, not audit events. If you need to prune
audit log entries on a schedule (e.g. for compliance windows),
do it manually via SQL or schedule an external cron job that
runs a `DELETE FROM audit_log WHERE created_at < ...`.

## Audit Destinations

The Audit Destinations page configures external streaming of
audit events. This is how you ship Lodge's audit log to a
SIEM, log aggregator, or compliance system in real time.

### Adding a destination

1. Go to **Admin → Audit Destinations**.
2. Click **Add destination**.
3. Fill in:
   - **Name**: descriptive label (e.g. "Splunk HEC")
   - **URL**: the HTTPS webhook endpoint
   - **Secret** (required, at least 16 characters): a shared
     secret used to sign each payload; the signature is sent in
     the `X-Lodge-Signature` header for verification
4. Click **Create**.

Each event is POSTed as a JSON payload to every active
destination within seconds of occurring. Events written while no
destination is enabled are kept in the audit log but are not sent
later: enabling a destination streams events from that point on. Failed deliveries are
retried with exponential backoff. The destination card shows
delivery status and the last successful/failed timestamp.

### Verifying webhook signatures

Lodge signs each payload with
HMAC-SHA256 and sends the signature in the
`X-Lodge-Signature` header. Your receiving service should
verify by computing `HMAC-SHA256(secret, request_body)` and
comparing against the header value.

### Removing a destination

Click the trash icon on the destination card and confirm. There
is no soft-disable today — removing the destination deletes its
config row. Re-add it from scratch if you want to resume
streaming to the same endpoint.
