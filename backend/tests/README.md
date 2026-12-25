# Backend test suite

Fast, hermetic tests for the Lodge backend. Two tiers:

- **`backend/tests/unit/`** — pure-function tests, no I/O. Cover the logic we
  cannot afford to regress: category classification, connector error
  categorization, SSRF guard, provider inference, model catalog registry helpers,
  ingestion tracker state machine.
- **`backend/tests/api/`** — FastAPI integration tests backed by a real
  Postgres (via service container in CI, or testcontainers locally if
  `TEST_DATABASE_URL` is not set). Cover the HTTP contract: auth, admin
  config allowlist, model CRUD + refresh, connector PATCH allowlist,
  OAuth next-param validation.

HTTP is globally intercepted by `respx` — any unmocked outbound call fails
loudly. Deterministic in-memory fakes (embedder, vector store, storage
provider) will land in `backend/tests/fakes/` alongside the first test
that needs them.

## Running locally

Prefer the host-native path for local development. The local test target points
`TEST_DATABASE_URL` at the per-worktree test database so the suite does not
start testcontainers or drop your migrated app database:

```bash
make dev-local-db
make test-backend-local
```

Pure unit tests do not need Postgres:

```bash
./scripts/dev-local-env.sh -- \
  uv run --no-project \
  --with-requirements backend/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  pytest backend/tests/unit -q
```

When `TEST_DATABASE_URL` is unset, the test suite falls back to testcontainers,
which requires Docker. The first run builds Lodge's own database image from
`docker/postgres/Dockerfile` (Postgres 16 with pgvector and PostGIS); later runs
reuse it.

A test that migrates or alters the schema needs its own database: use
`database_at_revision` in `support/historical_access.py` or the fixtures in
`support/isolated_reader_fixtures.py`. A module that leaves the shared database at
another revision fails.

The dev container path is still available when you need Docker parity. Install
the test dependencies once, then invoke pytest:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec -u root api \
    pip install -r backend/requirements-dev.txt

docker compose -f docker-compose.yml -f docker-compose.dev.yml exec \
    -e PYTHONPATH=/app \
    -e TEST_DATABASE_URL=postgresql://lodge:lodge@db:5432/lodge_test \
    api python -m pytest backend/tests/
```

First run: create the test database once.

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec db \
    psql -U lodge -d postgres -c "CREATE DATABASE lodge_test;"
```

### Unit tests only (no database needed)

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec \
    -e PYTHONPATH=/app api python -m pytest backend/tests/unit/
```

### Coverage report

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml exec \
    -e PYTHONPATH=/app \
    -e TEST_DATABASE_URL=postgresql://lodge:lodge@db:5432/lodge_test \
    api python -m pytest backend/tests/ --cov=backend --cov-report=term-missing
```

## CI workflow shape

GitHub Actions is currently manual-only while CI runs locally. The workflow
still preserves the tiered backend structure so automatic PR gates can be
re-enabled without rebuilding the matrix.

When automatic CI is re-enabled, pull requests should run a tiered backend
gate:

- `Backend Smoke Tests` runs the module registry, workspace capability, lineage
  capability, and stream-reader contract tests without service containers.
- `Backend Targeted Tests` runs any backend test files changed by the PR
  against Postgres and Redis service containers.
- `Backend PR Tests` is the stable required aggregate check for branch
  protection. It passes when the smoke and targeted test jobs pass, or when a
  PR does not touch backend-relevant paths.

The full coverage suite is intentionally heavier. `Backend Full Coverage` runs
`pytest -v --cov=backend --cov-report=xml` from manual workflow dispatches
today, and can be restored to pushes to `main` or scheduled runs when CI is
re-enabled. See `.github/workflows/ci.yml`.

## Writing new tests

- **Need a DB session**: take the `db_session` fixture. Every test gets its
  own savepoint that rolls back at teardown — no cleanup needed.
- **Need an HTTP client**: take `client` (unauthenticated), `user_client`
  (normal user), or `admin_client` (admin user). Tokens are pre-minted via
  `tokens.issue_token_pair`.
- **Need a project or connector**: take the `project` or `connector`
  fixture — they create a seeded row in the current `db_session`.
- **Need to mock an outbound HTTP call**: take the `mock_httpx` fixture and
  call `mock_httpx.get("https://...").mock(...)`. The global router asserts
  all httpx calls are mocked.
- **Need Redis**: take the `redis_client` fixture. `fakeredis` is monkey-
  patched into `backend.core.clients.redis.get_redis`.

The `app` fixture builds a minimal FastAPI skeleton. It does NOT run
`main.py`'s lifespan (no migrations, no model seeding, no zombie reaper).
If a test needs state the lifespan would normally create, seed it directly
into `db_session`.

## What to cover next

These are the biggest gaps:

- **Ingestion pipeline end-to-end** (`process_file` → chunks → embeddings)
  using the fake embedder + fake vector store
- **Worker dispatch** (`process_connector_sync`) with the fake drive
  provider to exercise the category dispatch loop
- **Search API** against pre-seeded documents + fake embeddings
