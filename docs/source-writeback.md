# Source write-back

Every edit to a mapped field is written to the original record in its
connected source. There is nothing to turn on: Lodge finds the cell through
lineage. An edit is written to its source, queued for it, or refused, so
Lodge and the source never drift apart. A field with no writable source is
read-only in apps and profile editors, and its tooltip gives the reason.

## Edits waiting for setup

When a field's source can take the edit once one setup step is done (the
login lacks the edit permission, it needs reconnecting, or lineage cannot
tell which column the value comes from and someone must pick it), an edit is
accepted: Lodge saves it, holds it against the value the source had, and
records it in the ledger as `queued` with the reason. The record shows a
clock beside the field: "Saved. Will reach (the sheet and cell) once Lodge may edit it.",
and the write-back review counts each source's waiting edits.

Once the step is done, the scheduler's `source_writeback_queue_1m` task
writes the waiting edits, up to 50 a minute, through the same conflict check
as any edit: a source changed meanwhile is refused (the next sync brings its
newer value into Lodge) or overwritten under `lodge_wins`. Any other block
(settings to review, a computed value, a record of a past event) refuses the
edit.

## Before publishing an app

The App Workspace toolbar opens the write-back review. It groups the app's
fields by original source, with the connector's icon and a link to open the
source. Each field reads **Writes back** or **Won't write back**, with the
reason. The headline names the outcome ("Edits to 12 fields won't reach 3
spreadsheets. Fix in 1 step.") and each step fixes in one click: allowing
the login to edit, reconnecting it, or choosing a column when lineage is
ambiguous. Fields that can never be written (computed values, past calendar
events) are listed as read-only, not as problems to fix. **Also sends to** lists
the app's actions that add something in another app, such as an Asana comment
or a Slack message, with what stops one that cannot be sent yet. The CLI reports the
same review on pull, push and publication. For registered external apps,
check Apps & API access.

Lodge matches literal SDK operation names and IDs to the properties their
effects change. Dynamic calls, direct edits and external apps get a
project-wide review, labeled as such, because their exact fields may vary.

The check reads saved configuration only. It cannot prove which code paths run,
whether a provider still grants access, or whether a specific row can be edited.
Preview a representative edit and check the result after saving.

## What counts as an edit

- A governed operation's effect that sets properties (`apply_action_writeback`),
  dated or flat.
- A person's profile edit (`PATCH /api/ontology/entities/{id}/profile`), dated
  or flat.
- A recorded change of value
  (`POST /api/ontology/entities/{id}/properties/{name}/changes`).
- A dated observation inserted or deleted
  (`/api/ontology/entities/{id}/timeseries`), including the agent's
  corrections.
- An operation run's target property edit, an accepted profile fact, a
  related record an operation reuses, a pipeline's property write-back node
  and attached region geometry.

A property is source-backed when an active tabular mapping that contributes
to the record maps it and the mapped row reaches a synced table. A property
that no mapping maps, or whose rows come only from uploads or tables built in
Lodge, is Lodge's own and is not written anywhere.

## Finding the source cell

The mapping's contribution names the mapping-table row the value was read
from.

- **Mapping reads a synced table.** The cell is that row's mapped column.
- **Mapping reads a table a transform builds.** Each transform stores, per
  output column, the input columns its expression reads (`source_columns` in
  the snapshot schema). Lodge follows those down to synced columns. A
  snapshot without that lineage is traced again from the transform's current
  SQL. When neither names the inputs, Lodge uses the same-named column of the
  synced tables. The row lineage every transform stores
  (`__lodge_row_sources`) then narrows the candidates to the rows the record
  was built from.
- **The value is computed** (a count, a label, a CASE over a label). It has
  no cell, so the field is read-only.

When lineage names more than one column, or the transform rewrites values,
the mapping's write-back settings declare the column (`sources`) and the value
map (`inverse_values`, Lodge value to source value). The review asks only in
that case. **Suggest** proposes a column and value map from observed pairs,
and an administrator confirms them. It samples mapping rows, follows their
lineage, and pairs each Lodge value with the cells behind it. A column is
suggested only when one source value stands behind each Lodge value, and only
when it spells the values or repeats them across rows.

A value is written only into cells that still hold the value Lodge read, or
its declared source form. Until a column is declared, an edit Lodge cannot
place is refused with the reason.

## Connectors

The following connectors support updates to individual source records.
The available fields and conflict checks depend on the provider.

| Connector | Record | Written | Conflict check |
|---|---|---|---|
| Google Drive (Google Sheets) | sheet row by position | editable cells without formulas | tab identity, the edited cell and up to five other cells on the row |
| HubSpot | contact, company, deal | properties HubSpot does not set itself | `updatedAt` |
| Salesloft | person | fields Salesloft does not set itself | `updated_at` |
| Asana | task | name, notes, due date | `modified_at` |
| Google Calendar | event | title, description, location (no guest email) | event `etag` |
| Google Workspace directory | staff account | given name, family name, organizational unit, suspended | digest of those fields |
| Quo | task | title, description, status | `revision` |
| Epicor | BAQ row by the connection's key columns | non-key fields | none |
| NetSuite | purchase order | memo | none |
| Paperless Parts | quote by number and revision | status | none |

Connectors that send messages or create records (Slack, SMS, e-signature,
warehouse inserts) and read-only connectors cannot edit one synced record.
An edit of their data is refused, and the field is read-only.

Google Sheets uses the row position recorded during sync. Lodge checks
the tab and other cells on the row before writing. If it cannot confirm
the position, sync again and review the row before retrying.
To enable edits on an existing Google Drive login, the owner opens
**Connections**, selects the login and checks **Change a row in a Google Sheet**
under **What Lodge can do**. Choose **Save and reconnect Google Drive**.
Sign in with the same Google account and allow both Drive reading and Sheets
editing. Canceling or granting only one permission leaves row editing off,
and edits of sheet fields stay queued.

This grants `google_drive.Row.update` on the existing login. The same projects
and scheduled syncs keep using it. The spreadsheet must be in the connection's
selection, and the Google account must be able to edit it. Adding rows and
moving rows between tabs require separate permissions.

A login whose stored Google grant already allows the edit gains it without
signing in again: the owner checks the permission and chooses **Save
changes**. A Google Calendar login holds event editing from its first sign-in,
so **Change a calendar event** needs no reconnect.

Staff accounts are written through the Google Workspace directory login. Its
owner checks **Change staff names, organizational units and suspension** and
chooses **Save and reconnect**, then signs in as a Workspace super admin or a
user-management admin and allows `admin.directory.user`. If the Workspace
restricts third-party apps, a super admin first marks Lodge as trusted in
Google Admin under **Security > Access and data control > API controls >
Manage third-party app access**. Lodge reads the account, checks that the name,
unit and suspension still match what it read, and updates only the edited
fields. A deleted account refuses the edit.

## Settings

Each mapping stores its settings in `source_writeback`. They are edited in the
mapping's settings (`PUT /api/ontology/tabular/mappings/{id}/source-writeback`)
and carried to new versions of the mapping.

- `conflict`: what happens when the source changed after Lodge read it.
  - `refuse` (default): nothing is written anywhere, and the editor sees both
    values.
  - `lodge_wins`: the source is overwritten and its newer value is kept in the
    property's history.

  A source row that no longer looks like the row Lodge read (a row inserted
  above it, a record deleted) is never overwritten. Connectors with no conflict
  check write only under `lodge_wins`.
- `sources` and `inverse_values`: the declared column and value map, used
  when lineage is ambiguous.

An edit that cannot be written is refused, with the reason (no writer, no
value map, a provider error). A login that does not allow the edit yet, a
login to reconnect, or a column still to be picked queues it instead. The retired `unwritable` setting is accepted and
ignored.

A value the source leaves blank for a record, with no cell to put it in (a
prospect with no row on the roster sheet yet), is not the source's. An edit of
it is kept in Lodge, and gives way once the source has a value of its own.

Sources are written from Main only. An edit made on a project branch is kept
on the branch and written when the branch merges: the merge writes each edit
as if it were made on Main, against the source value it was made over. The
merge has already committed by then, so a refused edit stays as Main's value
and is listed as not written: under `refuse` the next sync brings the
source's newer value back, under `lodge_wins` it waits for a retry. The merge
run reports the counts under `source_writeback`.

## Ordering and retries

- **Source first, then Lodge.** The source is written before Lodge commits.
  - Inside an operation run, writes wait until every effect succeeded, then go
    out inside the run's savepoint. A refused write fails the run and rolls back
    all of its effects.
  - When one edit reaches several cells and a later one is refused, Lodge tries
    to restore the earlier cells. If a row changed again or a provider
    refused the restoration, the error identifies the cells to review.
  - If Lodge fails to commit after the source was written, the source holds the
    newer value and the next sync brings it in, so the two converge.
- **Replays.** Every provider call goes through the writer's receipt
  (`connector_writeback_receipts`). Replaying the same run or request returns
  the stored result instead of writing twice. A new request for a value the
  source already holds is reported as written, not as a conflict.
- **Ledger.** Every attempt is a `source_writebacks` row, whatever happened.
  The mapping's "Not written to source" list shows the open ones. **Retry**
  writes the record's current value, planned against the source as it is
  then. A successful write closes earlier open rows for the property.

## Keeping an edit until the source agrees

An edit of a source-backed property leaves a hold on the record
(`properties._source_held`). Each mapping has a separate encrypted snapshot
of the source and Lodge values. A reader who can open the record cannot read
a restricted field through the snapshot. Materialization defers held fields
until it compares each mapping's contribution with that snapshot.

- **The source holds the Lodge value.** The hold is released.
- **The source still holds the old value.** The Lodge value stays.
- **The source changed to something else.** What happens depends on the edit
  and the policy:
  - If the edit reached the source, or the mapping refuses conflicts, the
    source's newer value wins. A time-varying property records it as a new
    point in its history.
  - Otherwise the Lodge value stays, and the difference is recorded for a
    retry.

## API

| Route | Purpose |
|---|---|
| `GET /api/ontology/tabular/mappings/{id}/source-writeback` | Settings, mapped properties, writable connector types, open count |
| `PUT /api/ontology/tabular/mappings/{id}/source-writeback` | Save settings (organization ontology managers) |
| `GET .../source-writeback/suggestions?property=` | Suggested source columns and value maps, with the observed pairs |
| `POST .../source-writeback/preview` | Preview the destination without sending the edit |
| `GET /api/ontology/tabular/mappings/{id}/source-writebacks` | Attempts, newest first (`open_only=true` for the not-written list) |
| `POST /api/ontology/tabular/source-writebacks/{id}/retry` | Write the current value again |
| `GET /api/ontology/entities/{id}/property-sources` | Each property's sources, plus `locked`: read-only properties and why |
| `GET /api/projects/{project_id}/ontology/effective?with_edit_locks=true` | Entity types with `read_only_reason` on each read-only property |

Edit responses carry `source_writeback`, one outcome per property and mapping
(`written`, `overwritten`, `unchanged`). A refused edit answers 409 and changes
nothing. Its `detail.source_writeback`, where a `conflict_refused` outcome carries
the source's current value beside the edit. Operation runs report outcomes on
`run.result.source_writeback`. A refused run fails with a message that names
both values.

### Hand edits and operation runs

Lodge sends the source only the values the record then shows. When a run writes
a property that a person has edited by hand:

| Whose value the run carries | Lodge and the source | `run.result` |
|---|---|---|
| A person's: someone signed in proposed, approved or ran it after the hand edit | Both get the new value | `replaced_hand_edits` names the property, and who edited it before and when |
| An automation's: an agent, API key, rule, schedule or pipeline, with no person deciding | Neither changes | `not_applied` names the property, with reason `hand_edit` |

A value the run computes (an agent's answer, a function's output) is the
automation's until a person approves that output. A dated value that does not
hold now is added to the property's history and reported in `not_applied` with
reason `not_current`. A run can therefore succeed with some of its values not
applied. The replaced value stays in the property's history.
A pipeline's `property_writeback` step marks such a row `not_applied` in its
output's `lodge_writeback` column.
