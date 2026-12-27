# HubSpot

HubSpot is available as a source connector, a pipeline writeback destination,
and a governed object action. Each project binding references an authorized
account for one HubSpot portal.

## Connect a portal

Lodge operators create an OAuth app with the HubSpot CLI, upload it, and add
each connecting HubSpot account to its approved accounts. Configure the callback
and CRM scopes listed in [provider sign-in apps](oauth-apps.md). Customers connect
through the provider sign-in button and choose the portal in HubSpot's consent
screen. They do not enter client credentials.

Add a **HubSpot** connector to the project and approve access. Lodge encrypts
the tokens. HubSpot access tokens expire after 30 minutes. Lodge refreshes them
through `/oauth/v3/token` under a database lock and stores the returned token.
Syncs and writes that share the connection never discard a refreshed token.

You can also connect a portal with a HubSpot **Service Key** (`Development >
Keys > Service Keys`) or legacy private app token (`pat-...`) by choosing
**Use an API key instead** in the connection dialog. Grant the CRM read scopes
(`crm.objects.contacts.read`, `crm.objects.companies.read`,
`crm.objects.deals.read`, `crm.objects.owners.read`) plus the matching `.write`
scopes for any write operations you approve in Lodge. Service keys do not expire
through OAuth refresh and identify the portal via `/account-info/v3/details`.

## Guided setup

The connection form shows a step-by-step guide beside the fields. It tells the
person connecting which HubSpot role they need (a Super Admin, or a user with
HubSpot Marketplace Access, because signing in installs the Lodge app into the
portal), how to approve the unverified-app checkbox before **Connect app**,
what the consent screen grants (view and edit contacts, companies, and
deals, and view owners), how to choose the record types to read, and how to
disconnect from HubSpot's Connected Apps page. The guide is the `setup_guide` on
the connector spec.

## Read records

Select the record types in the connector settings. The default set is contacts,
companies, deals, and owners. Notes are also available.

Every sync reads all pages of each selected type and upserts one table per
type, keyed by the HubSpot record `id`:

| Record type | Table | Associations kept on each row |
| --- | --- | --- |
| Contacts | HubSpot Contacts | companies, deals |
| Companies | HubSpot Companies | contacts, deals |
| Deals | HubSpot Deals | contacts, companies |
| Notes | HubSpot Notes | contacts, companies, deals |
| Owners | HubSpot Owners | none (active and archived owners) |

Rows carry every property the portal defines for that type, including custom
properties, as columns beside `id`, `createdAt`, `updatedAt`, and `archived`.
The `associations` column lists every associated record id by type. When a
record has more associations than HubSpot returns in one page, Lodge reads the
remaining pages. `_lodge_source_json` keeps the complete record as HubSpot
returned it.

This is a paginated full read, not change-data capture. Records deleted in
HubSpot stay in Lodge until an operator removes them in Lodge. Archived (deleted) CRM records are
not read. Rows commit in bounded batches (up to 5,000 rows or 16 MiB), so a cancelled or failed sync leaves
every completed batch readable, and the next sync rereads from the start.

## Write records

Choose **Write to a connected app** as a pipeline step or an object action's
execution adapter, select the HubSpot connection, the record type, and the
operation. HubSpot connections can write:

| Record type | Operations | Returned fields |
| --- | --- | --- |
| Contact | Create, Update | `id`, `updatedAt` |
| Company | Create, Update | `id`, `updatedAt` |
| Deal | Create, Update | `id`, `updatedAt` |
| Note | Create | `id`, `updatedAt` |

A record is a flat map of HubSpot property internal names to values, for
example `{"email": "athlete@example.com", "firstname": "Jordan"}`. Values are
text, numbers, true/false, or empty. Lodge sends the properties exactly as
given and HubSpot rejects unknown properties with its own error.

An update also names the record `id` and the `updatedAt` it was reviewed at.
HubSpot does not lock records, so Lodge reads the record immediately before
sending and refuses the update when its `updatedAt` changed. A change that lands
between that read and the write is not detected. Resolve a refusal by reviewing
fresh HubSpot data and approving a new update.

A note needs `hs_timestamp` and at least one of `contact_id`, `company_id`, or
`deal_id` (one id or a list). Lodge attaches the note with HubSpot's standard
note associations.

Writes queue for review by default and run in a worker with progress and
cancellation checks before sending. Cancelling prevents a queued write. It
cannot undo a record HubSpot already accepted.

## Retry and audit

HubSpot CRM writes accept no idempotency key. A durable receipt, keyed by the
portal, record type, operation, and record key, stores the requested record and
HubSpot's confirmed response. Repeating a confirmed write returns the receipt
without calling HubSpot again. Update keys include the reviewed `updatedAt`, so
the next reviewed update of the same record is a new write. Note creates are keyed by the run
that requested them, so one contact can collect a note from every run. Reusing a key with
different data fails explicitly. Lodge never retries a write by itself. If the
network fails after sending, the receipt records the failure and an operator
retry sends the same request once more. A duplicate contact email is refused by
HubSpot with its existing record id.

## Account access

The shared [connection walkthrough](account-access.md) controls who can use the
account and which write operations it may perform
(`hubspot.<RecordType>.<operation>`). New connections are private and
read-only. HubSpot's consent covers the whole CRM scope. Lodge still checks the
narrower per-operation grant before releasing the connection for each write.

## Errors and support

Lodge records HubSpot's correlation id with the HTTP status in server logs.
Failed sync jobs keep it readable in `result_details.hubspot_error.request_id`
with the complete provider response encrypted in `diagnostics_encrypted`.
Failed write receipts keep the complete response and correlation id in
`last_failure`.

Rate limits honor `Retry-After`: reads wait and retry up to five times, then the
sync fails as rate limited and the connector retry policy takes over. Writes are
sent once. A rejected token marks the account for reconnection. Missing scopes
classify as permission drift, invalid requests as configuration errors, and
HubSpot server failures as upstream errors.
