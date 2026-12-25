# DocuSign

DocuSign is available as a source connector, a pipeline writeback destination,
and a governed object action. A connection reads envelopes and their recipients
into tables, keeps each completed envelope's signed PDF as a project file, and
sends or voids envelopes after review.

## What you need before you start

- A DocuSign eSignature account. A free developer account works for testing.
- Each customer creates a private DocuSign integration key (Authorization Code
  Grant). A key shared across customers requires the DocuSign Partner Program.
  See [provider sign-in apps](oauth-apps.md). The deployment setting
  `LODGE_DOCUSIGN_OAUTH_HOST` chooses where users sign in:
  `account-d.docusign.com` for developer accounts or `account.docusign.com`
  (the default) for live accounts after DocuSign's go-live review.
- To receive status changes as they happen, a DocuSign administrator who can
  configure Connect and generate HMAC keys.

## Connecting an account

Add a **DocuSign** connection and sign in on DocuSign's consent screen. Lodge
asks DocuSign which account is your default signing account and binds the
connection to that account and its regional API address. To connect a
different account, make it your default account in DocuSign before signing in.
Tokens are encrypted, refreshed under a database lock, and rotated refresh
tokens are saved before any request uses them.

The connection form opens with a **How to connect** checklist that walks a
first-time user through signing in, the permission page, the settings below,
and the Connect key, each with the exact DocuSign menu path and what the key
looks like.

## Reading envelopes

| Setting | Meaning |
|---|---|
| Read envelopes changed since | The first sync reads every envelope whose status changed after this date (default 2000-01-01, which is the whole account). |
| Keep signed documents | Save each completed envelope's combined PDF, including the certificate of completion, as a project file. On by default. |
| Receive DocuSign Connect events | Accept Connect events for this connection (see below). Off by default. |

Each sync writes two tables, upserted by key:

- **DocuSign envelopes**, keyed by `envelopeId`. Every field DocuSign returns is
  kept. Nested values (recipients, custom fields) are complete JSON text.
  `signed_document_file_id` names the stored signed PDF.
- **DocuSign recipients**, keyed by `envelopeId` and `recipientId`, one row per
  signer, carbon copy, or other recipient, with `recipientGroup` naming its
  kind.

Later syncs read only envelopes whose status changed since the previous sync,
with a ten-minute overlap so changes recorded while a sync ran are read again.
The cursor is saved only after the tables commit, so a failed or cancelled sync
rereads the same window. A signed PDF is downloaded once per envelope. A
recipient's progress between envelope status changes (for example the first of
two signers finishing) appears through Connect events, or on the next sync
after the envelope's status changes.

## Receiving Connect events

After the connection is saved, its **Finish setup** panel lists two steps.
Events are processed in the background, so the connection's access must allow
background use.

1. **Send envelope updates to Lodge.** Select **Set it up for me** and Lodge
   creates a DocuSign Connect configuration named Lodge through DocuSign's API.
   This needs a DocuSign administrator. Anyone else can follow the steps shown
   in the panel: in DocuSign open **Admin > Integrations > Connect > Add Configuration >
   Custom**, name it Lodge, paste the address the panel shows into **URL to
   Publish**, set **Data Format** to JSON (SIM), turn on **Include HMAC
   Signature**, tick every envelope and recipient event, and save.
2. **Paste your DocuSign Connect key.** In DocuSign open **Admin > Integrations > Connect >
   Connect Keys**, select **Add Secret Key**, copy the key (44 characters ending
   in `=`), and paste it into the panel. DocuSign shows each key only once.
   Lodge checks the format before saving and keeps every key you paste, so a
   rotated key keeps working alongside the old one.

The panel shows each step as done once DocuSign has the configuration and the
connection has a key. Updates need Lodge on a public HTTPS address; elsewhere
the panel says so and envelopes update on each sync.

Lodge verifies every `X-DocuSign-Signature-N` header against the exact body
before storing anything. Each event is kept in a **DocuSign events** table, and
the envelope it names is then read again from DocuSign, so the envelopes and
recipients tables reflect DocuSign's own record rather than the event's claim.
Redeliveries of the same event are recognized and stored once. Delivery,
recovery, and cancellation follow [connector event ingestion](../api/connector-events.md).

## Sending and voiding envelopes

Choose **Write to a connected app**, the DocuSign connection, record type
**Envelope**, and an operation. The connection's grant must allow
`docusign.Envelope.create` or `docusign.Envelope.update`.

**Create** sends an envelope from a server template:

```json
{
  "templateId": "TEMPLATE_ID",
  "emailSubject": "Appearance agreement",
  "templateRoles": [
    {
      "roleName": "Athlete",
      "name": "Jordan Example",
      "email": "jordan@example.com",
      "tabValues": {"appearance_date": "2026-11-14", "fee": 2500}
    }
  ]
}
```

`tabValues` fills the template's text tabs by label. A role may also carry
DocuSign's native `tabs` object, `routingOrder`, or `clientUserId`. `status` is
`sent` (the default) or `created` to save a draft. `emailBlurb` and
`customFields` are passed to DocuSign as given. The write returns `envelopeId`
and `status`.

**Update** voids a sent envelope. It takes only `envelopeId` and
`voidedReason`. DocuSign does not let an integration change a sent envelope's
documents or signers, so a correction is a void followed by a new envelope.

DocuSign has no request idempotency key. Lodge stores its write receipt ID on
the envelope as a hidden custom field, `lodge_request_id`, and before sending
it looks for an envelope already carrying that ID from the last 30 days. A
delivery that reached DocuSign but timed out is therefore found and returned
instead of sent to the signers twice. Failures keep DocuSign's error code,
message, complete response, and `X-DocuSign-TraceToken` on the write receipt.
Lodge never retries a send on its own. Retrying from the review screen reuses
the same receipt.

## Purge

Purging the connection removes its tables and sync cursor. Signed PDFs remain
project files under the project's ordinary file retention.

References: [eSignature REST API](https://developers.docusign.com/docs/esign-rest-api/),
[Connect HMAC](https://developers.docusign.com/platform/webhooks/connect/hmac/).
