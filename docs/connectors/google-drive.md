# Google Drive connector

Google Drive imports files from a selected personal or shared drive folder.
Choose **Google Drive** in connector setup, choose who may use the account,
and click **Sign in with Google Drive**. After Google consent, browse drives and
folders by name. Select a folder or explicitly choose **Everything in this drive**,
then review and connect. Folder selection includes its descendants.

Account access is private by default. Project and organization sharing, write
permissions, and unattended use are separate controls. Files sync read-only,
and the connection can also write rows to Google Sheets (below). Lodge enforces the
selected resource scope even when Google's provider consent covers broader Drive
access. See [account access](account-access.md).

Read-only connections request Google's `drive.readonly` permission. The
`spreadsheets` edit permission is requested only when a Sheets row write action
is enabled for the account. Existing Google grants can still include permissions
approved earlier; Lodge continues to enforce the account's reviewed actions.

Lodge operators configure the Google application and enable the Drive API and
the Google Sheets API once. Customers do not enter client credentials. See
[provider sign-in apps](oauth-apps.md).

## Ingestion

After picking a folder, expand the per-category ingest section
for the connector. Each category has two
possible modes:

| Category | Modes | Notes |
|---|---|---|
| documents | `off`, `extract` | PDFs, Word, Google Docs, plain text, HTML — extracted to searchable text |
| spreadsheets | `off`, `tables` | CSVs and Excel / Google Sheets become queryable Postgres tables |
| images | `off`, `register` | Saved as original file assets for future OCR or transforms |
| audio | `off`, `register` | Saved as original file assets for future transcription or transforms |
| video | `off`, `register` | Saved as original file assets for future transcription or transforms |
| other | `off`, `register` | Anything else, including archives or raw data files, saved as original file assets |

Each synced spreadsheet row records its sheet row and first column, and for a
native Google Sheet the tab id, so a value can be traced back to the exact
cell and opened there (see Show lineage in `docs/operations/operating.md`). The first
sync after an upgrade reads every spreadsheet again to record them. A tab whose
title repeats after trimming spaces gets no positions rather than a wrong one.

`extract` and `tables` process the bytes immediately. `register`
stores the original file bytes as a Lodge FileAsset so a later transform can
parse or promote it. `off` skips the category entirely.

Large registered Drive files use server-side temporary staging rather than a
download to the operator's device. Lodge checks the complete download against
Drive's checksum, checks it against the configured file-safety limit and
scanner, and verifies the saved bytes before registering the file. The job
reports transfer progress and can be cancelled. A source that has changed or is
outside the selected folders at registration is rejected. Preview marks
files blocked by the size limit or a missing checksum before sync starts.
The default temporary staging limit is 7 GiB per file and can be configured
with `LODGE_CONNECTOR_STAGING_LIMIT_BYTES` for workers with sufficient scratch space.
Large transfers share one staging slot per worker replica.
Interrupted transfers retain cleanup records so the scheduled upload sweep can
reclaim unchecked or unreferenced cloud objects without deleting saved files.
Project deletion is refused while a transfer or its cleanup remains in progress;
retry the deletion after it finishes.

Every category is on by default: documents use `extract`, spreadsheets use
`tables`, and images, audio, video and other files use `register`. Set a
category to `off` to leave those files out.

Click **Preview** before the first sync to queue a non-destructive
managed-pipeline preview with file count, byte count, and estimated
LLM cost. Click **Run sync** to run immediately, or enable the connector
schedule with an interval preset for recurring managed-pipeline runs.

## Writing Google Sheets rows

A Google Drive connection can append, update, and move rows in a Google Sheet
through **Write to a connected app** (an object action or a pipeline step), with
the record type **Google Sheets row** (`Row`). Grant the connection
`google_drive.Row.create`, `google_drive.Row.update`, or `google_drive.Row.move`.
The connected Google account must be able to edit the spreadsheet.

**Reconnect required for existing connections.** Sheets writes need Google's
`spreadsheets` permission, which Lodge requests when row writes are enabled and records with
the connection. A Google Drive connection made before then keeps syncing files.
When an action or pipeline step that writes Sheets rows uses it, Lodge stops
before writing and says the connection was made before Lodge could edit Google
Sheets. **Sign in again** opens Google sign-in, and the step uses the new
connection once you approve.

Rows are addressed by tab name and the column headers in row 1, so reordering
columns does not change what is written. The one exception is an edit Lodge writes
back to the cell a synced value came from (see [Source write-back](../source-writeback.md)):
it addresses the row by the position the last sync recorded, which also works for
tabs with a title row above the headers or no unique key column, and proves the
row is unchanged by checking other cells of the row before writing.

| Operation | Fields | What happens |
|---|---|---|
| create | `spreadsheet_id`, `sheet`, `values` | Appends a row, placing each value under its header |
| update | `spreadsheet_id`, `sheet`, `key_column`, `key_value`, `values`, `expected` | Finds the one row whose `key_column` equals `key_value` and sets the listed cells |
| move | `spreadsheet_id`, `sheet`, `target_sheet`, `key_column`, `key_value`, `expected`, optional `values` | Appends the row to `target_sheet` (matching columns by header, `values` applied) and deletes it from `sheet` in one atomic Google batch update |

`values` and `expected` map column headers to values (one `Header = value` per
line in the action editor). The spreadsheet ID is the long ID in the sheet's URL.

`expected` is the row as it was reviewed. Lodge reads the row first and refuses
the write when any expected cell now shows a different value, so a reviewed change
never overwrites an edit made after review. It must include the key column, and
for an update every column being changed. Google Sheets has no compare-and-set,
so an edit made in the moment between that read and the write is not detected.
A key matching no row, or more than one row, is refused.

A move refuses to run when the source row has a value in a column the target tab
does not have, so no data is dropped. Values are written as entered data, never
evaluated as formulas, and a moved row keeps its original cell values and formats.
Each append request adds its own row. A repeated update or move of the same
reviewed row returns the stored result instead of writing again.

## Troubleshooting

If Google rejects sign-in, reconnect and confirm that the Google account can
access the selected drive. A Sheets write that reports the Google Sheets API is
disabled needs an operator to enable it in the Google Cloud project. Workspace administrators may need to approve Lodge.
An expired or revoked authorization requires a new sign-in. If a folder moves or
is deleted, reconnect with the intended selection rather than broadening an
existing shared account's scope through its project configuration.

A chosen folder or file that Google no longer returns for the signed-in
account (deleted, moved to the trash, or unshared) is never passed over
silently. This covers files picked for the connection and files turned on one
by one in its file settings. When some chosen items still open, the sync reads
them and the connection page and Run health name the lost ones. When none
open, the sync fails with a message such as "'Staff Access' can no longer
be opened by owner@example.com. Share it with that login again or pick its
replacement." Either way the tables and documents made from a lost item stay
as they are until it opens again. The same check applies to OneDrive, S3, and
Azure Blob connections whose file settings turn on only certain files.

Disconnecting prevents future account use. Data already imported remains subject
to the destination project's permissions and retention controls.
