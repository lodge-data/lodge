# Postgres (read-only) connector

For row insertion, choose **PostgreSQL**, select a table and unique key, and grant its connection INSERT permission. This also supports publicly reachable self-hosted PostgreSQL with verified TLS.


The Postgres connector mirrors rows from an external Postgres
database into an Lodge project. Each allowlisted table becomes
its own stream with an independent cursor, so large tables sync
incrementally instead of re-fetching every row on every run.

Unlike the file-source connectors (Drive, OneDrive), Postgres is
an **internal-state** source: Lodge persists a cursor per
table in the `connector_stream_states` table and only fetches
rows past the cursor on subsequent runs.

This guide walks through:

1. Creating a least-privilege read-only user in the source DB
2. Configuring network access between Lodge and the source
3. Creating the connector from the admin panel
4. Picking cursor fields and tuning the sync
5. Troubleshooting common failures

## Prerequisites

- Administrative access to the source Postgres database (to
  create a role and grant SELECT on specific tables).
- Network path from the Lodge api container to the source
  database on TCP port 5432 (or whatever port your source uses).
- A list of the tables you want to ingest. Each table must have
  an `updated_at` or `created_at` timestamp column, or a numeric
  `id` column for cursor tracking.

## 1. Create a read-only user

Run the following on the source database as a superuser (or any
role with CREATEROLE + GRANT privileges on the target schema).
Replace `lodge_ro` and `your-long-random-password` with your
own values.

```sql
-- Create the role with LOGIN and an explicit password.
CREATE ROLE lodge_ro LOGIN PASSWORD 'your-long-random-password';

-- Allow the role to connect to the database.
GRANT CONNECT ON DATABASE appdb TO lodge_ro;

-- Allow the role to see the schema.
GRANT USAGE ON SCHEMA public TO lodge_ro;

-- Grant SELECT only on the specific tables you want Lodge to
-- ingest. DO NOT grant `SELECT ON ALL TABLES` — the whole point
-- of the allowlist is to limit blast radius.
GRANT SELECT ON TABLE public.users TO lodge_ro;
GRANT SELECT ON TABLE public.orders TO lodge_ro;
GRANT SELECT ON TABLE public.events TO lodge_ro;

-- Optional: also let the role see information_schema (it can
-- already, but some hardened deployments block it). The
-- connector uses information_schema to auto-discover columns and
-- pick a cursor field.
GRANT USAGE ON SCHEMA information_schema TO lodge_ro;
```

**Defense in depth — why the connector still works without
these grants in a development setup**: The Lodge connector
always opens its transaction with `SET TRANSACTION READ ONLY`
and a `statement_timeout` (default 30s). Even if you accidentally
give it a role with broader privileges, it cannot issue writes
or run an unbounded query. But defense in depth means **also**
restricting the role at the GRANT level — the two layers catch
different classes of mistake.

**Testing the role**: connect as the new user from a
throwaway `psql`:

```shell
psql "host=your-db-host port=5432 user=lodge_ro dbname=appdb"
```

Run `\dt public.*` and confirm you see exactly the allowlisted
tables. Run `SELECT * FROM public.users LIMIT 1;` to confirm read
access. Run `INSERT INTO public.users (...) VALUES (...);` and
confirm you get `ERROR: permission denied for table users`.

## 2. Configure network access

The Lodge `api` container makes the outbound connection. It
runs on the `lodge_internal` Docker network with no published
host port for the api itself, so from the source database's
perspective the connection comes from the host running docker
(the Lodge VM).

Make sure:

- The source database's `pg_hba.conf` allows connections from the
  Lodge VM's public/private IP with `md5` or `scram-sha-256`
  authentication.
- Any firewall (cloud SG, UFW, corporate edge) between the two
  hosts permits TCP 5432.
- If the source is behind a VPN or in a separate VPC, the Lodge
  VM needs a route to it — usually via a bastion, VPC peering, or
  a private endpoint.

**Connection string sanity check**: from the Lodge host (not
inside the container), try:

```shell
psql "host=your-db-host port=5432 user=lodge_ro dbname=appdb sslmode=require"
```

If it works from the host, it will work from the api container
because both share the host's network. If it fails, fix the
network path before creating the connector — the failures at sync
time are much harder to diagnose.

## 3. Create the connector

In the admin panel, go to **Connectors → Add connector** and pick
**Postgres (read-only)** from the type dropdown. The dialog shows
the full Postgres configuration form.

Fields:

| Field | Required | Notes |
|---|---|---|
| Display name | Yes | Shown at the top level of the dialog. What you see in the connectors list. |
| Host | Yes | Postgres server hostname or IP. Do not include the port here. |
| Port | No | Defaults to 5432. |
| Database | Yes | The specific database name. |
| Username | Yes | The least-privilege role you created in step 1 (`lodge_ro`). |
| Schema | No | Defaults to `public`. |
| Tables to ingest | Yes | Allowlist of table names. Each becomes its own stream. Type a name, press Enter, repeat. |

Below the configuration fields, the credentials section has one field:

| Field | Required | Notes |
|---|---|---|
| Password | Yes | The role's password. Rendered as a masked input and stored encrypted at rest. |

Click **Create connector**. Lodge instantiates a
[`PostgresSource`](../../backend/core/connectors/sources/postgres/__init__.py)
in-memory to validate the config, then writes the encrypted
credential blob to the database. **It does not connect to the
source database at creation time** — the first connection
happens on the first sync. If you want to verify the connection
before committing to a full sync, click **Preview** on the connector
row in Pipelines and check for errors.

## 4. Cursor discovery and how incremental sync works

On every sync, the connector opens a read-only transaction and
walks each allowlisted table. For each table:

1. `PostgresSource.streams()` queries `information_schema.columns`
   to discover the column list, then picks a cursor field in this
   order:

   - `updated_at` if present (any type)
   - `created_at` if present (any type)
   - a numeric `id` column (`integer`, `bigint`, `smallint`)

   If none of those exist, the connector raises
   `PostgresSchemaError` and the sync fails with
   `schema_mismatch`. Add one of the supported columns or remove
   the table from the allowlist.

2. `PostgresTableStream.read_records()` batches SELECTs with
   `WHERE cursor_field > :last_cursor ORDER BY cursor_field
   LIMIT 1000` (or whatever `connector_postgres_batch_size` is
   set to).

3. After every 100 records (or `connector_stream_checkpoint_every`
   setting) the current cursor is UPSERTed into
   `connector_stream_states` so a worker restart mid-sync can
   resume from the last checkpoint.

4. Each row is serialized to JSON and flows through the
   `record_ingester` path — it does not go through the file
   handlers, because there are no bytes to extract. The data is
   indexed for semantic search alongside the document corpus.

## 5. Troubleshooting

**`config_invalid: Postgres source missing required config.host`**
One of the required config fields was blank. Re-open the connector
in the admin UI and fill in the missing field. This error fires at
create time before any DB connection is attempted.

**`config_invalid: Postgres source requires config.tables to be
a non-empty list`**
The tables allowlist was empty. Add at least one table.

**`schema_mismatch: Table public.users has no cursor field`**
The table doesn't have `updated_at`, `created_at`, or a numeric
`id` column. You can either:
- Add a `created_at timestamp default now()` column to the source
  table.
- Remove the table from the allowlist.
- Use a database view that adds a computed `created_at` column
  and ingest the view instead of the raw table.

**`auth_revoked: password authentication failed for user
lodge_ro`**
The password in Lodge doesn't match what the source DB
expects. Either the password was rotated, or the role was
dropped and recreated. Edit the connector's credentials via
`PATCH /api/connectors/<id>` (the admin UI doesn't currently let
you edit credentials without re-creating the connector — this is
a known gap).

**`auth_revoked: permission denied for table public.orders`**
The role doesn't have SELECT on one of the allowlisted tables.
Run the `GRANT SELECT` from step 1 for that table and re-try the
sync.

**`network: connection to server at "your-db-host" (10.0.1.5),
port 5432 failed: Connection refused`**
Network path between the Lodge api container and the source
DB is broken. Check firewall rules and the source DB's
`pg_hba.conf`. Test from the Lodge host shell:

```shell
docker compose exec api bash -c 'psql "host=your-db-host port=5432 user=lodge_ro dbname=appdb" -c "select 1"'
```

**`upstream_5xx: canceling statement due to statement timeout`**
A query hit the per-statement timeout (default 30 seconds). This
usually means a table is missing an index on its cursor field.
The fix is on the source side — add an index:

```sql
CREATE INDEX CONCURRENTLY idx_users_updated_at ON public.users (updated_at);
```

Or, if you can't add an index, raise the timeout in `.env`:

```shell
LODGE_CONNECTOR_POSTGRES_STATEMENT_TIMEOUT_SECONDS=120
```

and restart the api container. This only affects the Postgres
connector's own queries.

**I want to backfill a table from the beginning.**
The per-stream cursor lives in the `connector_stream_states`
table. Reset a specific stream with:

```sql
DELETE FROM connector_stream_states
WHERE connector_id = '<connector-uuid>' AND stream_name = '<table-name>';
```

The next sync will start from the table's earliest cursor value.
Note: this does NOT delete already-ingested rows — if you want to
completely re-ingest, also use the **Purge synced data** button on
the connector row in Pipelines.

## Security model

- **SQL injection**: All table / schema / column identifiers flow
  through `psycopg2.sql.Identifier`, which double-quotes and
  escapes. No user-supplied string ever reaches the DB as raw
  SQL. The allowlist itself is the trust boundary — the operator
  decides which tables the connector can read.
- **Read-only enforcement**: Every session runs
  `SET TRANSACTION READ ONLY`, so the connector cannot issue
  INSERT / UPDATE / DELETE / DDL even if the role's GRANT
  permissions would allow it.
- **Query cost**: `statement_timeout` prevents runaway queries
  from consuming DB resources. The default 30s is conservative;
  raise it if your tables need more time.
- **Credentials at rest**: The password is encrypted with
  `LODGE_SECRET_KEY` before landing in
  `connector_configs.credentials_encrypted`. Secret rotation
  invalidates all connector credentials — see the
  [operating guide](../operations/operating.md#secrets-rotation-runbook).

## Under the hood

- [`PostgresSource`](../../backend/core/connectors/sources/postgres/__init__.py)
  owns config validation, stream discovery, and error
  classification.
- [`PostgresTableStream`](../../backend/core/connectors/sources/postgres/table_stream.py)
  handles per-stream batch reads with cursor tracking.
- Stream state lives in
  [`backend/models/connectors/stream_states.py`](../../backend/models/connectors/stream_states.py)
  — a composite-PK SQLModel with a JSONB `state_json` column.
- The record ingester at
  [`backend/core/connectors/ingesters/record_ingester.py`](../../backend/core/connectors/ingesters/record_ingester.py)
  adapts JSON rows to the pipeline's document-shaped interface.
- Tunable settings:
  - `connector_postgres_statement_timeout_seconds` (default 30)
  - `connector_stream_checkpoint_every` (default 100)
