# Salesloft

Salesloft is available as a source connector, a pipeline writeback destination,
and a governed object action. Each project binding references an authorized
account for one Salesloft team.

## Connect a team

A Salesloft team admin registers a private team OAuth application in the
customer's own team unless Lodge is partner-allowlisted, as described
in [provider sign-in apps](oauth-apps.md). Customers connect through the
provider sign-in button. Salesloft grants the access configured on the
application, so the authorize request carries no scopes.

Access tokens expire after two hours. Salesloft issues a new refresh token on
every refresh. Lodge refreshes under a database lock and stores the new pair
before using it, so concurrent syncs and writes never reuse a spent refresh
token.

Salesloft offers no public sandbox. Verify a new connection against a real team
with records you are allowed to change.

## Guided setup

The connection form shows a step-by-step guide beside the fields. It tells the
person connecting that Lodge sees only what the Salesloft user they sign in as
can see (a team admin sees the team, a standard user sees their own records),
what the consent screen grants, how to choose the record types to read, how to
find a cadence id, and how to disconnect from Salesloft. It also states the pause
limit plainly: Salesloft's public API has no per-person pause inside a cadence,
so Lodge offers removal from the cadence (history kept) and `do_not_contact`.
The guide is the `setup_guide` on the connector spec, and the grant list labels
the two cadence writes "Add to cadence" and "Remove from cadence (history kept)".

## Read records

Select the record types in the connector settings. The default set is people,
accounts, cadences, and cadence memberships. Email activities and call
activities are also available.

| Record type | Table | Endpoint |
| --- | --- | --- |
| People | Salesloft People | `/v2/people` |
| Accounts | Salesloft Accounts | `/v2/accounts` |
| Cadences | Salesloft Cadences | `/v2/cadences` |
| Cadence memberships | Salesloft Cadence Memberships | `/v2/cadence_memberships` |
| Email activities | Salesloft Email Activities | `/v2/activities/emails` |
| Call activities | Salesloft Call Activities | `/v2/activities/calls` |

Every sync reads all records of each selected type and upserts one table per
type, keyed by the Salesloft `id`. Nested values, such as a person's owner,
custom fields, and tags, are kept as JSON text. `_lodge_source_json` keeps the
complete record.

Salesloft charges extra rate-limit cost for page numbers above 100. Lodge
instead walks each list by `updated_at`, oldest change first, restarting at
page one from the last change it saw. Records that share a timestamp are read
once. A record changed during the sync is read again at its new position and
the table keeps its latest values.

This is a full read, not change-data capture. Records deleted in Salesloft stay
in Lodge until an operator removes them in Lodge. Rows commit in bounded batches (up to 5,000 rows or 16 MiB), so a cancelled or
failed sync leaves every completed batch readable.

## Write records

Choose **Write to a connected app** as a pipeline step or an object action's
execution adapter, select the Salesloft connection, the record type, and the
operation.

| Record type | Operations | Returned fields |
| --- | --- | --- |
| Person | Create, Update | `id`, `updated_at` |
| CadenceMembership | Create, Remove | `id` |

A Person record uses Salesloft's person fields, such as `email_address`,
`first_name`, `last_name`, `title`, `do_not_contact`, `custom_fields`, and
`tags`. A new person needs `email_address`, or `phone` and `last_name`. An
update also names the person `id` and the `updated_at` it was reviewed at.
Lodge reads the person immediately before sending and refuses the update when
`updated_at` changed. Ids are returned as text.

**Add to a cadence** is a CadenceMembership create with `person_id` and
`cadence_id`, and optionally `user_id` to enroll the person on behalf of a
teammate. Salesloft enforces its own cadence ownership rules.

**Pause outreach** has two forms, because Salesloft's API cannot pause a single
membership:

- A CadenceMembership **Remove** with the membership `id` and its reviewed
  `added_at` takes the person off that cadence. Salesloft keeps the membership
  history. Adding the person again later starts a new enrollment, and the
  changed `added_at` makes an old removal request stale. When the person is
  already off the cadence, Lodge reports `removed: false` and sends nothing.
- A Person **Update** with `do_not_contact: true` stops all outreach to that
  person across cadences until it is set back to false.

Writes queue for review by default and run in a worker with progress and
cancellation checks before sending. Cancelling prevents a queued write. It
cannot undo a change Salesloft already accepted.

## Retry and audit

Salesloft accepts no idempotency key. A durable receipt, keyed by the team,
record type, operation, and record key, stores the requested record and the
confirmed response. Repeating a confirmed write returns the receipt without
calling Salesloft. Person update keys include the reviewed `updated_at` and
removal keys include the reviewed `added_at`. Cadence adds are keyed by the run
that requested them, so one person can be added to several cadences. Reusing a key with different data
fails explicitly. Lodge never retries a write by itself. A network failure after
sending is recorded on the receipt and an operator retry sends the request once
more.

## Account access

The shared [connection walkthrough](account-access.md) controls who can use the
account and which write operations it may perform
(`salesloft.Person.create`, `salesloft.Person.update`,
`salesloft.CadenceMembership.create`, `salesloft.CadenceMembership.remove`).
New connections are private and read-only.

## Errors and support

Lodge logs each response's HTTP status and request id. Failed sync jobs keep
the request id readable in `result_details.salesloft_error.request_id` with the
complete provider response encrypted in `diagnostics_encrypted`. Failed write
receipts keep the complete response, including Salesloft's field validation
messages, in `last_failure`.

The rate limit is 600 cost per minute, shared by every integration on the team.
Reads honor `Retry-After` up to five times, then the sync fails as rate limited
and the connector retry policy takes over. Writes are sent once. A rejected
token marks the account for reconnection.
