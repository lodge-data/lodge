# Dropbox Sign

Dropbox Sign is available as a source connector, a pipeline writeback
destination, and a governed object action. A connection reads signature
requests and their signers into tables, keeps each completed request's signed
PDF as a project file, and sends or cancels requests after review.

## What you need before you start

- A Dropbox Sign account. Live signature requests need a paid API plan.
  **Send test requests** works on any account.
- The account's API key from **Settings > API** in Dropbox Sign.

## Connecting an account

Add a **Dropbox Sign** connection and enter the API key. The key is encrypted
with the connection. It authenticates API requests and also verifies the
account's event callbacks, which Dropbox Sign signs with the same key. The
connection reaches one Dropbox Sign account. Lodge uses API key access because
Dropbox Sign signs account callbacks with the account's API key in either case.

The connection form opens with a **How to connect** checklist: open
**Settings > API** in Dropbox Sign (the checklist links straight to the API
settings page), select **Generate key**, and
paste the 64-character key. Dropbox Sign has one account callback, so setting
it up for Lodge replaces any callback address already on the account.

## Reading signature requests

| Setting | Meaning |
|---|---|
| Include the whole team's requests | Read requests sent by every team member, not only this account. Off by default. |
| Keep signed documents | Save each completed request's signed PDF as a project file. On by default. |
| Send test requests | Requests Lodge sends are non-binding test requests. Works on any account. |
| Receive Dropbox Sign events | Accept account callbacks for this connection (see below). Off by default. |

Each sync reads every page of requests and upserts two tables:

- **Dropbox Sign signature requests**, keyed by `signature_request_id`, with
  every field Dropbox Sign returns. Nested values are complete JSON text.
  `signed_document_file_id` names the stored signed PDF.
- **Dropbox Sign signers**, keyed by `signature_id`, one row per signer.

Dropbox Sign offers no changed-since filter, so a sync is a complete paginated
read. Requests are never deleted by Dropbox Sign, so the tables stay complete.
A signed PDF is downloaded once per request.

## Receiving events

After the connection is saved, its **Finish setup** panel shows **Send request
updates to Lodge**. Select **Set it up for me** and Lodge sets the account
callback URL through Dropbox Sign's API. Dropbox Sign tests the address before
saving it, and Lodge answers that test. To do it by hand, open **Settings > API**
in Dropbox Sign, paste the address the panel shows into **Account callback**,
select **Test**, then **Save**. Events are processed in the background, so the
connection's access must allow background use.

Lodge parses the callback's `json` field, checks `event_hash` (HMAC-SHA256 of
`event_time` and `event_type` keyed by the API key) before storing anything,
and answers `Hello API Event Received`, which Dropbox Sign requires before it
stops retrying. Each event is kept in a **Dropbox Sign events** table. The
request it names is then read again from Dropbox Sign, so the request and
signer tables reflect Dropbox Sign's own record. Test callbacks are kept in the
events table and change nothing else. Delivery, recovery, and cancellation
follow [connector event ingestion](../api/connector-events.md).

## Sending and cancelling requests

Choose **Write to a connected app**, the Dropbox Sign connection, record type
**SignatureRequest**, and an operation. The connection's grant must allow
`dropbox_sign.SignatureRequest.create` or `dropbox_sign.SignatureRequest.update`.

**Create** sends a request from one or more templates:

```json
{
  "template_ids": ["TEMPLATE_ID"],
  "subject": "Appearance agreement",
  "signers": [
    {"role": "Athlete", "name": "Jordan Example", "email_address": "jordan@example.com"}
  ],
  "custom_fields": [{"name": "appearance_date", "value": "2026-11-14"}]
}
```

`ccs`, `title`, `message`, `signing_redirect_url`, `signing_options`, and up
to nine `metadata` keys are passed as given. Test mode comes from the
connection setting, not the record. The write returns `signature_request_id`
and `status`.

**Update** cancels an incomplete request and takes only
`signature_request_id`. Dropbox Sign does not let an integration change a sent
request's documents or signers.

Dropbox Sign has no request idempotency key. Lodge stores its write receipt ID
in the request's metadata as `lodge_request_id` and, before sending, looks for
it among the account's newest 100 requests. A delivery that reached Dropbox
Sign but timed out is found and returned instead of sent twice. Failures keep
Dropbox Sign's error name and message, the complete response, and its request
ID when one is returned on the write receipt. Lodge never retries a send on its
own.

## Purge

Purging the connection removes its tables. Signed PDFs remain project files
under the project's ordinary file retention.

References: [Dropbox Sign API](https://developers.hellosign.com/api/reference/),
[Event callbacks](https://developers.hellosign.com/docs/events/overview/).
