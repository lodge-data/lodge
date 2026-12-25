# Refresh access-column statistics

Access migrations add `access_tuple_id` and `own_access_tuple_id` without
rewriting existing rows. PostgreSQL can retain the old table statistics until
enough later writes trigger autoanalyze. Without statistics for the new columns,
row policies can make the planner underestimate an otherwise open project and
choose repeated scans of revision membership during Library reads.

Migration `0690a` analyzes only those two columns on public tables with Lodge's
record, vector, or endpoint access policy. It leaves row policies, grants, and
stored data unchanged. Each table uses a two-second lock timeout; blocked
maintenance fails instead of waiting indefinitely.

The same operation can be reviewed and rerun with the configured migration-owner
connection:

```bash
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 --with-requirements backend/requirements.lock python scripts/refresh-access-statistics.py
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 --with-requirements backend/requirements.lock python scripts/refresh-access-statistics.py --apply
```

The command refuses a role that does not own every selected table, before
analyzing any table. It prints each refreshed table and columns. The default
command prints the exact SQL without executing it.

Before and after maintenance, compare `pg_stats.null_frac` for the access columns
and `EXPLAIN (ANALYZE, BUFFERS)` for the same caller, tenant, filters, and data.
Run reads as `lodge_app` with `rolbypassrls=false`. Record row-count equality and
planner estimates as well as elapsed time; warm-cache timing alone does not
establish a query improvement.

## Exact entity counts

Migration `0690b` replaces `ix_entities_active_branch_type` concurrently. It
preserves the `(project_id, project_branch_id, entity_type)` keys, the active-row
predicate, and the existing `tenant_id`, `valid_from`, `updated_at`, and `id`
included columns. It adds `access_tuple_id`, which the record access policy
must inspect even when the count itself needs no row values.

The old index remains usable while its replacement builds. Interrupted or
invalid builds are repaired on retry; a completed replacement remains usable
if execution stops between dropping the old index and renaming the new one.
The build may wait up to 15 minutes without blocking ordinary table reads or
writes. Drop and rename waits remain bounded to 5 seconds. Run it through the
normal migration-owner deployment procedure; do not change RLS or server
planner settings to make a count faster.

Check the actual production plan with `EXPLAIN (ANALYZE, BUFFERS)`, the exact
caller, tenant, branch, filters, and result count before and after. An
index-only scan still fetches heap pages that are not marked all-visible.
Inspect `pg_class.relallvisible`, `relpages`, and `pg_stat_all_tables.n_dead_tup`
when interpreting results; zero heap fetches in a freshly vacuumed native test
does not predict zero production heap fetches.
