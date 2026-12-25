# External data plane

Use this topology when a project can outgrow one Lodge VPS. The API host keeps
HTTP, scheduling, realtime collaboration, and web delivery. Durable data and
heavy work live outside it:

| Concern | External service | What leaves the VPS |
| --- | --- | --- |
| Originals, generated artifacts, Parquet snapshots | Azure Blob or S3 | Corpus and artifact disk growth |
| Ontology, lineage, application rows, vectors | PostgreSQL 16 with extensions | Database disk, WAL, indexes, vector indexes |
| Jobs and short-lived coordination | Redis | Broker memory and persistence |
| Full-text search | OpenSearch, when enabled | Search heap and index disk |
| Ingestion, extraction, transforms, resolution | Separate Lodge worker host | CPU, RAM, and transient scratch pressure |
| Iceberg table data and metadata files | Same Azure Blob or S3 object store | Large-table warehouse files |

This topology does not make a single file free to process. Connector ingestion
currently holds one source object in worker memory, and transforms may create
temporary Parquet files on the worker. Size the worker for the largest object
and transform, while total project size remains off the API host.

## Required services

Provision PostgreSQL 16 with `vector`, `pg_trgm`, `btree_gin`, and preferably
`postgis` available to the Lodge database owner. The database and pgvector URLs
may point to the same cluster. Use provider-managed backups and point-in-time
recovery instead of running Lodge's host-local WAL-G flow against a managed
database.

Provision Redis on a private network or with TLS (`rediss://`). Redis is a
broker and coordination store, not a corpus store. Provision external
OpenSearch only when full-text indexing is enabled; semantic vectors remain in
PostgreSQL/pgvector.

Configure `.env` on both the API host and worker host with the same durable
service endpoints and object-store identity:

```bash
LODGE_DATABASE_URL=postgresql://user:password@postgres.example:5432/lodge?sslmode=require
LODGE_PGVECTOR_CONNECTION_STRING=postgresql://user:password@postgres.example:5432/lodge?sslmode=require
LODGE_REDIS_URL=rediss://redis.example:6380/0

LODGE_OBJECT_STORAGE_BACKEND=azure
LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL=https://account.blob.core.windows.net
LODGE_OBJECT_STORAGE_AZURE_CONTAINER=lodge-objects

LODGE_OPENSEARCH_ENABLED=true
LODGE_OPENSEARCH_URL=https://search.example:9200
LODGE_OPENSEARCH_USER=lodge
LODGE_OPENSEARCH_PASSWORD=<secret>
```

For a non-Azure worker, use an Azure service principal through
`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, and `AZURE_CLIENT_SECRET`, or a
connection string. On Azure compute, prefer managed identity. Both the API and
worker need access because either process may read or write object artifacts.

Run the fail-closed topology check before deployment:

```bash
make external-check
```

It rejects local `db`, `redis`, `opensearch`, and loopback endpoints, requires
cloud object storage, verifies API/worker/scheduler endpoint parity, and checks
that the external Compose overlay removed local heavy-service dependencies. It
never prints configured URLs or credentials.

## API/control host

On the public Lodge host:

```bash
make external-up-control
docker compose -f docker-compose.yml -f docker-compose.external.yml \
  exec api alembic -c backend/alembic.ini upgrade head
```

The command starts API, scheduler, realtime, nginx, and document/sandbox
sidecars. It does not start PostgreSQL, Redis, OpenSearch, or a Dramatiq worker.

## Worker host

On a private compute host with the same reviewed Lodge revision and `.env`:

```bash
make external-up-worker
```

The worker consumes the shared Redis queues and writes results to the shared
PostgreSQL and object store. Do not start the scheduler here; one scheduler per
deployment prevents duplicate periodic dispatch. Scale worker process/thread
counts only after checking database capacity and model-provider rate limits.
Worker startup accounts for its separate system and principal SQL pools, control
transactions, heartbeat, progress, and
thread-local vector pools and refuses to start above
`LODGE_WORKER_DATABASE_CONNECTION_BUDGET`. That budget covers the worker
service only; reserve separate PostgreSQL headroom for API processes, the
scheduler, migrations, and operator sessions.
Both SQL pools use `LODGE_WORKER_DATABASE_POOL_SIZE` and
`LODGE_WORKER_DATABASE_MAX_OVERFLOW` independently. Their capacity must exceed
the actor thread count so retained run sessions leave room for nested tool
authorization. The default two-process worker reserves at most 46 connections.

## Azure-backed Iceberg

To keep large table files out of PostgreSQL and off local disks:

```bash
LODGE_ICEBERG_ENABLED=true
LODGE_NEW_TABLE_STORAGE_FORMAT=iceberg
LODGE_ICEBERG_WAREHOUSE_PREFIX=iceberg
```

With `LODGE_OBJECT_STORAGE_BACKEND=azure`, Lodge roots the warehouse at
`abfss://<container>/<prefix>` and PyIceberg/PyArrow uses the configured Azure
account with ambient Azure identity. Iceberg bypasses Lodge's object-encryption wrapper;
Azure Storage Service Encryption protects the warehouse at rest.

These settings apply to tables created after the switch; existing tables keep
their engine. Follow [Iceberg for new tables](iceberg-production-enablement.md)
to enable, verify and roll back on production.

## Shutdown and verification

Run `make external-down` on each host to stop that host's Lodge services while
preserving volumes. After startup verify:

```bash
curl -fsS https://your-lodge-host/healthz/ready
docker compose -f docker-compose.yml -f docker-compose.external.yml ps
```

The API host must not show `db`, `redis`, `opensearch`, or `worker`. The worker
host must show `worker`, `uno`, and `sandbox-runner` only.
