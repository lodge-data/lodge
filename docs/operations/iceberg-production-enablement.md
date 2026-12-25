# Iceberg for new tables: production enablement

This runbook turns on the Apache Iceberg DataTable engine for tables created
from the switch onward. Existing tables keep the native Parquet engine they
were created with. Nothing here migrates or rewrites existing data.

Turning it on is an environment change on the production host. Infrastructure
and production configuration changes require explicit operator approval for the
specific change; this document describes the change, it does not authorize it.

## What changes and what does not

| Behavior | With `LODGE_NEW_TABLE_STORAGE_FORMAT=iceberg` |
| --- | --- |
| Uploads, connector syncs, SQL and Python transform outputs, materialized outputs created after the switch | Iceberg |
| Tables that existed before the switch, including when re-ingested or re-synced | Unchanged: native |
| A branch working copy of a Main table | The Main table's engine, whatever new tables use |
| A table created inside a branch | Iceberg |
| Branch merge | Main keeps its engine; the branch's rows are committed to it |
| Reads (preview, SQL, agent SQL catalog, exports, evidence bundles, BI, materialization inputs and recovery) | Same results for both engines |
| Hard delete, project delete, branch purge | Drop the catalog row and delete every warehouse file of the table |

A table's engine is fixed when the table is created, because its transactions
are readable only through the engine that wrote them. The contract tests in
`backend/tests/contracts/tables/` hold this: every `DataTable(...)` in product
code chooses its engine, nothing reassigns `storage_format`, and each key table
path runs under both engines.

Known differences, none of which changes results:

- Incremental tabular materialization keeps an identity-file index for native
  sources only. Iceberg sources take the full-scan path (the run metrics record
  `identity_index_storage_fallback`), so large incremental re-materializations
  of Iceberg sources read more data than native ones.
- Iceberg tables have no compaction or snapshot-expiry worker. The table info
  API (`include_maintenance`) reports data-file and snapshot pressure against
  `LODGE_ICEBERG_DATA_FILE_COUNT_ATTENTION_THRESHOLD` (128) and
  `LODGE_ICEBERG_SNAPSHOT_COUNT_ATTENTION_THRESHOLD` (512).
- Moving a project to another tenant does not relocate either engine's stored
  data: native blob keys and Iceberg namespaces both carry the old tenant.
  Do not move a project that holds tables until that job relocates storage.

## Where the data lives

- **Catalog:** PyIceberg's `SqlCatalog` in the application Postgres, schema
  `iceberg_catalog` (migration 0317), tables `iceberg_tables` and
  `iceberg_namespace_properties`. The first process that uses the catalog
  creates both tables and their tenant row-level security as the schema owner
  (`LODGE_DATABASE_MIGRATION_URL`), then serves the catalog as the runtime role.
  Set `LODGE_ICEBERG_CATALOG_URI` only to put the catalog in a separate
  database; the same bootstrap applies there.
- **Warehouse:** the object store Lodge already uses. With
  `LODGE_OBJECT_STORAGE_BACKEND=azure` the warehouse root is
  `abfss://<LODGE_OBJECT_STORAGE_AZURE_CONTAINER>/<LODGE_ICEBERG_WAREHOUSE_PREFIX>`.
  The storage account comes from `LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL` or
  the `AccountName` of `LODGE_OBJECT_STORAGE_AZURE_CONNECTION_STRING`. An
  account key or SAS in the connection string is passed to PyArrow; without
  either, PyArrow uses the host's ambient Azure identity, which needs
  *Storage Blob Data Contributor* on the container (the role Lodge's object
  storage already needs).
- **Layout:** `<prefix>/t_<tenant hex>__p_<project hex>/dt_<datatable hex>/`
  with `data/` and `metadata/` inside. Every warehouse read and write is metered
  and admitted against tenant and deployment storage limits, like other objects.
- **Encryption:** Iceberg files bypass Lodge's Fernet wrapper so standard
  Parquet readers can read them. Azure Storage Service Encryption covers them
  at rest; confirm the account's encryption settings (Microsoft-managed or
  customer-managed key) meet the deployment's policy before enabling.
- **Tenant isolation:** each catalog row's namespace carries its tenant, and a
  `lodge_tenant_isolation` policy on both catalog tables limits a tenant to its
  own namespaces (and untenanted legacy ones). FileIO also refuses a warehouse
  path outside the active tenant.

## Preconditions

1. The release containing the parity fixes (catalog rollback restore, engine
   fixed at creation, branch copies inheriting the engine, full warehouse
   deletes, catalog row-level security, Iceberg recovery reads) is deployed and
   healthy. Confirm the deployed revision includes
   `backend/core/tables/iceberg/catalog_security.py`.
2. `alembic current` on production reports head, which includes 0317 (the
   `iceberg_catalog` schema).
3. The API, both worker services (`worker`, `agent-worker`) and the scheduler
   read the same environment file, so they agree on the engine.
4. `LODGE_DATABASE_MIGRATION_URL` is set for those services: the catalog
   bootstrap creates its tables and policies as the owner.
5. A dry run in the demo or a staging stack with Azure object storage has
   passed the verification below.

## Enable

Add to the production environment file (`/opt/lodge/.env`):

```bash
LODGE_ICEBERG_ENABLED=true
LODGE_NEW_TABLE_STORAGE_FORMAT=iceberg
LODGE_ICEBERG_WAREHOUSE_PREFIX=iceberg
```

Optionally raise the upload parse cap for large files, which the Iceberg
engine can hold (the default 500000 also applies to native uploads):

```bash
LODGE_MAX_INGEST_ROWS=5000000
```

Then roll the services through the normal deploy so every process restarts with
the same values. A process left on the old values keeps creating native tables,
which is safe but splits new tables across engines until it restarts.

## Verify

Run these in a scratch project in a test tenant, never in a customer project.

1. **New table engine.** Upload a small CSV. `GET /api/tables/{id}` reports
   `storage_format: "iceberg"`; the preview shows the rows.
2. **Catalog and warehouse.** As the owner role:

   ```sql
   SELECT table_namespace, table_name, metadata_location
   FROM iceberg_catalog.iceberg_tables
   WHERE table_name = 'dt_' || replace('<datatable id>', '-', '');
   ```

   The `metadata_location` is under the `abfss://` warehouse root, and the
   container holds `data/` and `metadata/` files at that path.
3. **Row security.** `SELECT relrowsecurity FROM pg_class WHERE oid =
   'iceberg_catalog.iceberg_tables'::regclass;` returns true, and
   `pg_policies` lists `lodge_tenant_isolation` on both catalog tables.
4. **Existing tables untouched.** Re-sync a connector table that existed before
   the switch; it still reports `storage_format: "native"` and its version
   history opens.
5. **Writes.** Append to and upsert into the new table through a connector or
   the transactions API; each version in the table history reads back the rows
   of that version.
6. **SQL and agent.** Query the new table in a SQL transform and through the
   agent's SQL tool; both return its rows.
7. **Branch.** In a branch, edit the new table and a pre-existing native table,
   then merge. Both Main tables show the branch's rows and keep their engines.
8. **Materialization.** Map the new table to the ontology and materialize; the
   entities appear with the table's values.
9. **Delete.** Hard-delete the scratch table. Its catalog row is gone and its
   warehouse directory holds no files.

## Watch

- API and worker logs for `IcebergNotEnabledError`, `IcebergStorageConfigError`,
  `Could not restore` (a rolled-back commit whose catalog pointer could not be
  put back) and `not deleted` (a warehouse file a delete could not remove).
- Storage admission refusals for tenants close to their storage limits:
  Iceberg files count against the same limits.
- Table maintenance pressure on high-frequency streaming tables.

## Roll back

**Stop creating Iceberg tables:** set `LODGE_NEW_TABLE_STORAGE_FORMAT=native`
and keep `LODGE_ICEBERG_ENABLED=true`, then redeploy. New tables are native
again; tables already on Iceberg keep working, and their branch copies stay on
Iceberg.

**Do not set `LODGE_ICEBERG_ENABLED=false` while any Iceberg table exists.**
Their reads and writes fail with `IcebergNotEnabledError` and their deletes
leave the warehouse files behind. Count them first:

```sql
SELECT count(*) FROM data_tables WHERE storage_format = 'iceberg';
```

Disable the engine only once that count is zero. Any table that has to move
back to native is re-created from its rows (export and re-upload, or re-run its
producer); there is no in-place engine change.
