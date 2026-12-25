# SQL transform inputs

Named DataTable inputs can declare the columns their SQL query needs:

```json
{
  "kind": "datatable",
  "id": "<source-table-id>",
  "name": "measurements",
  "columns": ["subject_id", "recorded_at", "value"]
}
```

Use the alias in SQL, for example `SELECT subject_id, sum(value) FROM
measurements GROUP BY subject_id`. Native Parquet reads decode only the selected
columns. Every live row at the pinned input transaction remains available;
column selection does not sample or limit rows. Source tables are unchanged.

`columns` must be a non-empty list of unique names, compared without case.
Missing or ambiguous names fail execution before output is written. `SELECT *`
exposes the selected fields only. Omit `columns` to expose the complete input.
Selection requires a named DataTable input; query-backed document inputs do not
support this option. Iceberg inputs expose the selected fields after their
normal snapshot read.

Named SQL inputs are read sequentially in batches and staged in a private
temporary DuckDB database. Each query uses one DuckDB thread and a 512 MB
buffer budget, so the entire decoded source is no longer held in memory.
The staged snapshot supports repeated references and self-joins without
re-reading the source. Temporary input files are removed on success or failure;
an unreadable input fails the run instead of producing a partial result.
Timestamp columns retain the stored Parquet precision and timezone, including
timezone-free timestamps; the table metadata's generic SQL type does not add UTC.
The returned result and its final table conversion still consume memory
proportional to the output size. External file and network access remain
disabled while executing user SQL.

The existing project, tenant, quota, SQL safety and snapshot-lineage checks
still apply. Run large transforms as managed-pipeline steps so worker admission,
progress and cancellation remain available.
