# Load testing the public read path

This page describes the load-testing tool in `scripts/loadtest`, which measures
the reads that ontology-backed apps make.

## The tool

```bash
# 1. a local development stack (see CONTRIBUTING.md), migrated and seeded
# 2. synthetic data of the scenario's shape, written through the real cache builders
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.lock \
  python -m scripts.loadtest.seed --scenario scripts/loadtest/scenarios/sports_analytics_360.yaml
# 3. build the summary projections a worker would (local stacks run none)
... python -m scripts.loadtest.warm --project-id <uuid>
# 4. stepped concurrency
LODGE_LOADTEST_PROJECT_ID=<uuid> LODGE_LOADTEST_EMAIL=... LODGE_LOADTEST_PASSWORD=... \
  python -m scripts.loadtest --scenario scripts/loadtest/scenarios/sports_analytics_360.yaml \
  --base-url http://127.0.0.1:<api-port> --steps 1,5,10,25,50 --step-duration 30
```

- `--think-scale 0` removes pauses to find the ceiling; `--only-flow NAME`
  isolates one read; `--max-parallel` is requests in flight per user (8, as
  the App Workspace host bridge).
- Output: per-endpoint p50/p95/p99 of successful requests, error rate, failures
  grouped by status and the server's stated reason, throughput, and per-journey
  time, at each step. `--json-out` / `--markdown-out` keep it.
- `count_queries` reports database round trips per request per pool, which does
  not move with machine load the way throughput does.
- `bench_cached_reads --project-id <uuid> [--rtt-ms 1.5] [--show-sql]` measures a
  read-cache hit (cohort summary, entity page, relationship traversal, 304
  revalidation) on the seeded and warmed project: statements per pool,
  access-setting stamps, transactions, total round trips and wall time.
- A scenario is YAML: `vars`, `flows` (sequential and `parallel` steps,
  `foreach`, offset and cursor pagers, `extract`, `nonempty`), a `session`
  mix, and an optional `seed` block. No app knowledge lives in the tool.
  The runner accepts loopback targets only and rejects scenario requests or
  login paths that leave the selected origin. Use an isolated local database
  and Redis instance; a loopback URL can still be a proxy to a shared system.

Local numbers are for comparing changes on one machine. Other load on the
machine can move them by 2x, so compare query counts as well as timings, and do
not read a local result as the capacity of a different deployment.

## Request admission

`python -m scripts.loadtest.bench_admission` runs the request-admission
middleware around an empty handler on a local database and reports latency,
throughput and statements per request. `--rtt-ms 1.5` adds a network round trip
to every statement, which imitates a managed database in the same region.
