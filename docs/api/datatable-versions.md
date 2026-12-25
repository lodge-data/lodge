import VideoEmbed from '@site/src/components/VideoEmbed';

# DataTable versions

Lodge keeps every committed DataTable version. Restoring history never moves or
deletes the existing chain: it reads the complete selected version and writes a
new current snapshot. That new snapshot is itself versioned, auditable, and can
be reversed with another restore.

The DataTable info page exposes the same flow in **Table operations → Versions**.
Each row shows its effective total row count. Use **Preview** to inspect a
historical version without changing the current table, or **Restore** to open a
confirmation before the worker-backed restore starts. Active restores show
operator-readable progress and can be cancelled before the new snapshot is
committed.

## Restore a version in Lodge

<VideoEmbed src="V5yT0O_56cU" title="How to restore an earlier version of a table" caption="A short how-to video. The steps are written out here too." />

1. Open the table and scroll to **Versions**.
2. Select **Preview this version** to check its rows.
3. Select **Restore this version**, then **Restore as new version**. Lodge adds the old rows as a new current
   version and keeps all of the history.

## List versions

`GET /api/tables/{table_id}/transactions?limit=100&offset=0`

Each transaction includes:

- `effective_row_count`: complete table rows at that version, not only rows in
  the individual commit;
- `is_current`: whether the transaction is the table's current head;
- the transaction operation, creation time, row delta, and provenance metadata.

## Restore a version

`POST /api/tables/{table_id}/transactions/{transaction_id}/restore`

The response is `202 Accepted` with a durable restore-run record. Lodge rejects
a transaction from another table and refuses to queue or commit a restore while
a connector is actively writing the target table.

## Monitor or cancel

- `GET /api/tables/{table_id}/restore-runs`
- `POST /api/tables/{table_id}/restore-runs/{run_id}/cancel`

Restore-run states are `queued`, `running`, `completed`, `failed`, or
`cancelled`. Progress and failure messages are persisted for operator review.
Queue, cancellation, and completion are recorded in the audit log.

## Locate a cited row

`GET /api/tables/{table_id}/source-row?row_key=...` resolves a stable row ID or
a tabular ontology source identity across the complete readable table. It
returns `first_row_index` (zero-based, without a header), `matching_rows`,
`identity`, and the served `transaction_id`. No match returns a null position
and zero matches. Multiple rows can share one ontology identity; the response
reports their count and identifies the first.

The endpoint uses the preview reader's row order and accepts the same
`branch` and `as_of_transaction` pins. It requires project access and the
read-content export policy. Conflicting source identities return 409; an
unavailable source snapshot returns 410. Spreadsheet citation links select
the matching row after the engine is ready. Edited workbooks match the
identity against their current cells, while server-backed sheets load the
page containing the returned position.
