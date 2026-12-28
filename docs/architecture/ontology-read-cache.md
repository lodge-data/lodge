# Ontology read cache

Three reads that public apps call on every screen are answered from stored,
already-encoded bytes whenever the answer cannot differ between callers:

* `GET|POST /api/ontology/entities/page` without relationship filters, with
  `view=summary` or a `fields` projection (the compact directory page);
* `GET /api/ontology/entities/page` relationship-filtered summary pages when
  the relationship and access fences prove they are caller-invariant;
* `POST /api/ontology/entities/timeseries-snapshot/batch` in cohort mode;
* `POST /api/ontology/relationships/traverse` (the relationship traversal; see the
  relationship fence below).

Everything else (the unprojected full view, other relationship and snapshot
options, explicit-id batches) is computed per request exactly as before.

The cache stores bytes, not authorization. Every request still authenticates,
resolves the caller's project capabilities, enforces content-read export controls,
and writes the audit and disclosure records a computed read writes. The cache
replaces only the computation of a result that is identical for every caller.

## When a response is cached

A response is stored and served only when the project's **fence** says it is
caller-invariant. One statement reads the general fence (`read_fence`). The caller-dependence
probe belongs to `modules/permissions/data_access/caller_dependence.py`:
`lodge_project_has_access_tuples(:project_id)`.

Any interned record, protected-property, or operation requirement makes the general
project fence caller-dependent, including for relationships and reads in other
branches. Row security and operation admission then compute the caller's response
on every request unless the narrower page proof below applies. A relationship
restriction also disables shared entity-page caching. Tenant administrator
capabilities do not substitute for a clearance. Enabled
classification rules and transient record holds also disable shared responses,
including before the project has its first access tuple. This is checked on every
request, so a queued classification cannot replay bytes stored before it began.

Projects with cross-project relationship definitions or persisted foreign links
bypass the shared read cache. This includes links whose foreign type definition
was later removed: their endpoint or its access rules can change in another
project without advancing this project's cache version.

Compact entity pages and cohort summaries have a narrower exception: an unrelated
private asset does not prevent sharing when a database proof establishes that the
ontology inputs and entity profiles are open to every caller. Search and
source-document page filters do not use this exception. The proof fails closed if
a policy clock trigger is missing,
the current transaction has changed policy, or any relevant input is restricted.
Its policy version is part of the cache fence, so a policy change makes old bytes
unreachable. The request still passes the same project authorization and compliance
checks before consulting the cache. A cohort also requires a current source fence
and a fresh summary projection. The narrower proof requires one additional database
statement on each eligible lookup in a caller-dependent project.
The open-input proof lets PostgreSQL plan each protected-input check separately,
so a project with many unrelated access tuples need not materialize them all
before checking the inputs.

Relationship-filtered summary pages may use the narrower proof only when both
version-trigger families are installed and every bundled relationship has a
resolved, open source and open slots. The database checks the caller's project
access and the bundle's row-security policies before evaluating that proof; an
unexpected policy or row-security configuration disables sharing. Pages with a
selected related-ID body,
source-document filter, search, snapshot, or included relationship details remain
uncached. A restricted edge, endpoint, or bundled slot disables sharing.

Two conditions belong to the cache itself: the active version triggers must be
installed and enabled (checked once a minute per process), and the reading
transaction must not have written a versioned table. Its own uncommitted writes
share one log row with writes still to come.

`tests/unit/test_caller_dependence.py` pins the canonical tuple, rule and hold probe. The key also
carries the caller's capability class for converted access claims, although an
invariant project has no access tuple and returns the same bytes to every caller.

When neither the project-wide nor the applicable narrower proof allows sharing,
the route computes the response for the caller and sets no `ETag`.

## What identifies a request

The page key is every query parameter the caller sent, grouped by name and sorted
(`prop` and `related_prop` values are sorted too, since filters combine with AND).
The cohort key is the whole validated request body plus every query parameter. Both
are built from the request, not from a list of parameters, so a parameter or field
added to a route changes the key by default. Tests pin this for every declared
parameter and every request-model field.

The cohort `as_of` is part of the request: send the window end, as both SDKs do,
not the current time, to share an entry.

## Surviving deployments: the format version

The identity carries `READ_CACHE_FORMAT_VERSION`
(`backend/modules/ontology/read_cache/format_version.py`), not the deployed build, so
the many deploys a day that leave response code alone keep every stored response.
The risk is a change that does alter response bytes while the old bytes stay
reachable. `format_contract.json` records a hash of the source of the modules that
compute or serialize the two responses (`format_contract.SOURCES`: the route
handlers, the page computation, hydration, visibility and ordering, the cohort and
summary pipeline, the columnar and compact wire encoders, record rendering, the
response models, and the identity itself) beside the version it was recorded under.
`tests/unit/test_read_cache_format_contract.py` fails when they disagree. The author
then either:

* bumps `READ_CACHE_FORMAT_VERSION` when the change can alter any response byte (every
  stored response of the old version becomes unreachable), or
* re-records the hash with a one-line justification when it provably cannot (a
  comment, a log line, a refactor with identical output).

Both are done with
`LODGE_SECRET_KEY=<any strong value> python -m backend.modules.ontology.read_cache.format_contract record "<why>"`,
which appends the version, hash and justification to the file's history. A module that
starts shaping a response belongs in `SOURCES`.

## Validity: the data version

`read_cache_changes` holds one row per project and transaction that changed any
input of a cached read. Statement-level triggers append the rows
(`backend/migrations/read_version_triggers.py`, built on `generated_triggers`).
The historical installer remains frozen. Live fences and dependency tests use
`backend/modules/ontology/read_cache/versioned_inputs.py`, which excludes the two
access tables retired by migration 0709:


| Table | Why the read depends on it |
| --- | --- |
| `entities` | rows, names, properties, archive state, branch ownership |
| `ontology_property_values`, `ontology_property_definitions` | ordering, filters, property types |
| `entity_type_definitions` | world-view strata |
| `entity_profiles` | display-name overrides |
| `asset_avatars` | `avatar_url` |
| `entity_search_terms` | search |
| `entity_graph_revisions`, `entity_graph_revision_memberships`, `entity_graph_effective_memberships`, `entity_graph_effective_membership_completions` | active revision membership (merged entities are hidden) |
| `project_branch_changes`, `project_main_members` | branch copy-on-write and layered Main membership |

The relationship traversal depends on a second family, installed by revision 0646 and
checked separately (`RELATIONSHIP_VERSIONED_TABLES`), so a database that has not run it
still serves every entity read from the cache. The family writes to the same project log,
so a relationship write also moves the version of the project's entity reads:

| Table | Why the traversal depends on it |
| --- | --- |
| `entity_relationships` | stored edges, their type, review state, valid time, branch ownership and record requirements |
| `tabular_relationship_bundles`, `tabular_ontology_mappings` | bundled edges and the relationship types their mappings declare |
| `entity_tabular_contributions`, `ontology_projection_runs` | a bundle is visible only once its source row's contribution and its projection run exist, and both commit after the bundle |

The active-revision pointer (`projects.active_entity_graph_revision_id`, and the same
column on `project_branches`) picks the revision a read resolves through, and the
repair in `ensure_baseline_entity_graph_revision` rewrites it from the revision table
without touching any table above. A row-level `AFTER UPDATE OF` trigger guarded by
`WHEN (OLD.col IS DISTINCT FROM NEW.col)` logs the owning project only when the pointer
actually changes, so the other writes to those hot rows never invalidate anything.

Triggers cover every writer: ORM flushes, Core statements, `COPY`, upserts (both
the insert and the update trigger fire), cascades and ad hoc SQL. A truncated
versioned table bumps every project. The log is append-only: a trigger never updates
a shared row, so concurrent writers never wait on one another, and compaction only
deletes committed rows and inserts one replacement.

A traversal entry has no replay spec, so the next visitor after a change pays
one miss and stores the new bytes. A cacheable relationship-filtered summary
page carries its filters and time bounds in its replay spec. The refresher
checks both version-trigger families and the same scoped access proof as the
request, and rechecks them before storing a scoped result.

Deployment-wide leases limit relationship-page refresh concurrency (one by
default); a lease expires after the worker's time limit if a worker cannot
release it. If all slots are held or Redis is unavailable, the refresh is
skipped before its access proof runs. Foreground reads retain their own fill
coordination and never wait for a background refresh.

A project's version is `(max(id), count(*))` over its log rows, read in one scan.
Identity values are taken when a statement runs, not when its transaction commits,
so a transaction that took the lower id and committed last leaves `max(id)`
unchanged and raises the count. Compaction replaces a busy project's rows with one
row of a higher id, so no version ever repeats.

The cohort read has one more input the log cannot see: the sources the packed
projection was built from, one row per active mapping (its version, its data
table's live transaction, its property definitions and its coverage run), and
whether the project holds direct observations
(`backend/modules/ontology/timeseries/summary_sources.py`). The fence probe of a
cohort read selects them in the same statement as the data version, so they cost
no round trip of their own, and their hash is part of the cohort fence. Direct
observations, or a source with no completed coverage run, leave nothing to fence
the projection and the read is not cached. The graph revision the projection's own
revision also hashes is not repeated in the fence: the data version already moves
with it. These tables are read on every hit rather than versioned, because a data
table's live transaction moves on every commit, mapped or not, and versioning it
would invalidate every cached page of the project. A response built from a stale or
missing projection (`summary_projection.fresh` is not true) is never stored.

Every table a computed read touches is either versioned or reviewed as needing no
version, with a test that writes through its real writer
(`tests/integration/test_read_cache_dependencies.py` and
`test_read_cache_exemptions.py`).

### The property-definition lookup

Computing a page also needs the project's property definitions, which a large project
holds by the thousand. `property_values/definitions.py` reads four columns of them
(not ORM rows) and keeps the result per process, per tenant, project, branch scope and
ambient caller tenant, valid for exactly the data version it was read at. Each lookup
pays one indexed version probe, so a definition written through the other API process
is seen on the next read. A transaction that has itself written a versioned table, and
a database without the version triggers, read uncached.

## What a hit costs

A hit still authenticates the caller, resolves authorization and runs the project
compliance gates on every request; only the computation is skipped. Its database
work is pinned by `tests/integration/test_read_cache_hit_cost.py`: seven statements
for a project member using the general fence (the user, the project, the direct grant and its role, the
group grants, the tenant grants, and the fence probe), in two transactions (the
control-pool user lookup and the request's own). The project row is loaded once per
request and kept loaded for the session (`backend/core/db/session_pins.py`), so the
export-control, IRB and FERPA gates and the tenant lookup reuse it. `api_calls`
metering adds no statement: it counts in memory and flushes once a second
(`backend/enterprise/middleware/api_call_metering.py`). A gzip-accepting client
receives the stored bytes without the server decompressing them.

`scripts/loadtest/bench_cached_reads.py` measures it on a local stack (statements,
access-setting stamps and transactions per hit, and wall time, with `--rtt-ms` to
stand in for the managed-database round trip; `--show-sql` lists every statement).

## Wire behaviour (raw HTTP, generated SDKs, hand-written SDKs)

A stored response is byte-identical to the response the route computes. Cached
responses add `ETag`, `Cache-Control: private, no-cache` and `Vary: Accept-Encoding`.

Stored bytes are gzip. A client that accepts gzip receives them as stored with
`Content-Encoding: gzip` (nginx leaves an already encoded response untouched, and
keeps its strong `ETag`); others receive them decompressed. The two representations
carry different strong validators: the gzip form's ends in `-gz`. Either validator
revalidates the other, because `If-None-Match` is compared per RFC 9110 weakly and
ignores the coding suffix.

`GET /entities/page` honours `If-None-Match` with `304 Not Modified` and no body (the
audit and disclosure records are still written). Browsers revalidate automatically;
the SDKs and server-side HTTP clients do not send the header and receive `200` as
before. `POST` cohort reads return the `ETag` and always `200`.

Concurrent cacheable page and cohort misses for the same identity and version use a
Redis lease across API processes. The owner releases it after its after-response cache
write finishes; other processes wait without holding database sessions or worker threads.
After a local or remote fill wait, or a wait for a cold summary projection, the
request clears its project-authorization memo and rechecks grants and data freshness
before reading. Followers of a shared cohort fill also wait without holding a worker
thread and honor the request's database budget. Cold projection waits release the
request thread between bounded Redis and snapshot checks. A lease expires after the 55-second
database read budget plus a 10-second store margin if its owner disappears. During that
time a matching request may receive a retryable busy response. An initial Redis failure
bypasses coordination; an unobservable in-progress fill returns a retryable busy
response. Oversized or otherwise unstorable responses are computed again rather than
shared through Redis.

## Operating

| Setting | Default | Meaning |
| --- | --- | --- |
| `LODGE_READ_CACHE_ENABLED` | `true` | off: reads always compute |
| `LODGE_READ_CACHE_TTL_SECONDS` | 7 days | reclaims unused entries; validity never depends on it; a hit renews it |
| `LODGE_READ_CACHE_MAX_ENTRY_BYTES` | 4 MiB | largest stored entry, measured compressed; larger responses are computed every time |
| `LODGE_READ_CACHE_GLOBAL_BUDGET_BYTES` | 96 MiB | stored bytes (entries and specs) for the whole cache; past it the least recently hit entries are evicted |
| `LODGE_READ_CACHE_TOUCH_SECONDS` | `60` | a hit is recorded at most this often per entry and process |
| `LODGE_READ_CACHE_REFRESH_RECENT_SECONDS` | 24 h | only entries hit within this are recomputed after a change |
| `LODGE_READ_CACHE_REFRESH_QUIET_SECONDS` | `30` | a project must have had no change this long before its entries are recomputed |
| `LODGE_READ_CACHE_REFRESH_PER_PROJECT` | `4` | entries recomputed per project and minute |
| `LODGE_READ_CACHE_RELATED_REFRESH_CONCURRENCY` | `1` | deployment-wide related-page refresh slots |
| `LODGE_READ_CACHE_REFRESH_PROJECTS_PER_TICK` | `10` | projects handed to a worker per minute |
| `LODGE_READ_CACHE_REFRESH_MAX_LOAD_PER_CPU` | `0.7` | refreshing yields above this one-minute load per CPU |
| `LODGE_READ_CACHE_REFRESH_MAX_ACTIVE_QUERIES` | `12` | refreshing yields at this many running database statements |
| `LODGE_READ_CACHE_LOG_COMPACT_ROWS` | `512` | log rows a project may hold before compaction |

Redis is shared with the job broker and does not evict, so the cache enforces its own
budget: every key has a TTL, a running byte counter (`:used`, with per-entry charges
in `:sizes`) is charged before each write, and a write that would pass the budget
first evicts the least recently hit entries (`:lru`, scored by last hit, renewed by a
hit at most once per `LODGE_READ_CACHE_TOUCH_SECONDS` per entry and process, after the
response is sent). A response larger than the per-entry cap is never stored. The
periodic task `ontology_read_cache_maintenance_1m` compacts the change log and
re-measures the real keyspace to correct the counter and the recency index. Hit-path
reads use a 50 ms connect and 100 ms socket timeout with a circuit breaker: after a
Redis failure the cache is bypassed for five seconds, so a slow Redis costs one
request one timeout. Every Redis failure, out-of-memory included, is a cache miss. The
summary projection cache keeps its own Redis budget; the two add together.

To clear everything, delete the `lodge:rcache:v1:` prefix; nothing else depends on
it. Metric: `lodge_read_cache_total{surface,outcome}` with outcomes `hit`, `miss`,
`not_modified`, `dependent` and `ineligible`.

## Recomputing after a change

An entry is fenced by its project's data version, so a write makes the project's
entries stale. Without help the next visitor pays the miss (ten seconds for a large
cohort). The refresher recomputes the entries visitors actually use, ahead of them.

Beside each entry Redis holds its *spec* (`:s:`): the surface, project, tenant, branch,
capability class, entity type and the normalized request. It holds no user, role,
token or address. Every minute `ontology_read_cache_refresh_1m` (no database work, so
it cannot hold the shared scheduler) reads a bounded window of recently hit specs
from Redis and enqueues one job per project and branch on the `maintenance` queue,
under a lease so one is in flight. The scheduler tracks which groups in the window
were queued and retries busy leases before advancing to the next window. Each project's
candidate batch rotates on successive visits, so older recent entries are not
permanently hidden behind the newest 16. The Redis progress keys expire after one day;
losing them may repeat work but cannot make a stale response valid. The job
(`backend/workers/read_cache_refresh.py`, logic in
`backend/api/ontology/read_cache_refresh.py`), for each selected stale entry:

1. waits until the project has had no change for the quiet period, and yields while
   the host load or the number of running database statements is over its limit;
2. re-checks the caller-dependence fence and, for an eligible compact page or
   cohort, the narrower open-input proof. A response that can depend on the caller is never
   precomputed for nobody;
3. computes with the same code a request runs (`compute_entity_page`,
   `read_timeseries_summary_cohort`) for the identity's capability class. The
   worker stamps the project tenant and a clearance-free system reader so operation
   gates evaluate in the right tenant, and records no user;
4. never builds a summary: a cohort that would need foreground summarization is
   skipped, since the summary projection workers own that;
5. records the read against the system actor (`system:read-cache`, event
   `ontology.read_cache.refresh`, reason "read cache refresh"), only once the result is
   known to be stored. A decision that depends on the caller during the computation
   drops the spec instead of recording;
6. stores under the same identity at the new fence without renewing the entry's
   recency, so an entry nobody reads again leaves the refresh window.

For reads using the narrower proof, the worker checks the data, source and policy
fences again after computation and skips the write if any changed.

At most `LODGE_READ_CACHE_REFRESH_PER_PROJECT` entries are recomputed per project and
minute. A failing entry backs off for ten minutes without blocking the others.

## Hosted-app reads, per viewer

The shared cache above stores only responses that are identical for every caller.
A hosted app's project usually has access tuples, so its reads depend on the
viewer and the shared cache computes every one. Three hosted-app reads therefore
have a second, per-viewer cache (`backend/api/public_apps/viewer_read_cache.py`):
`/api/public-apps/{link}/ontology/operational-runtime`, `.../entities/page` and
`.../relationships`.

**What it stores.** The encoded response bytes one viewer received, gzip-compressed
in the same Redis store, budget, LRU and TTL as the shared cache. The entry is never
served to anyone else: its identity carries the build, the publication and its
revision, the tenant, the approved source projects, the read's project, Main, the
read, every field of the verified principal (person, guest or anonymous link
viewer, with organization and roles), and the normalized request parameters.

**What it never replaces.** A request authenticates, resolves the publication by
its link (revoked, unbound or unreleasable publications fail first), admits the
viewer and enters the publication's read scope before it looks up an entry. Only
the computation is skipped. Viewing as another person, FERPA-protected projects,
and projects with IRB or export-control metadata (each read checks a protocol or
records a disclosure) are computed every time. So is a project linked, directly or
through other projects, to one of those, and one of more than 32 projects linked
together.

**When an entry is valid.** Migration 0907 adds a per-project, per-input journal,
`lodge_private.read_input_changes`. The policy clock's statement triggers
(`network_analysis_changed`) write it for every data and access table they watch,
and `read_input_changed` triggers cover the rest a hosted read touches: entity
profiles, search terms and tombstones, avatars, type and property definitions,
object states, operation runs, the publication's App Workspace and approved
sources. `lodge_public_app_read_fence(project, inputs)` digests the project's
active graph revision with the `(max(id), count)` of each input's rows. Any
committed write to any input, including a grant, revoke, rule, hold or membership
change, moves the fence, so the old entry is unreachable from the next request on.
A project with cross-project links takes its fence over every project those links
reach, in either direction (`lodge_private.linked_projects`, migration 0983),
because their records and access decide what its reads return.
Changes no cached read can observe are not journaled, and changes only some reads
observe are journaled as a facet (`lodge_private.read_input_observation`,
migrations 0909 and 0911). A tabular projection run re-projects identical content
many times an hour, so this decides whether the cache ever hits on a project fed by
a recurring sync:

- **`entity_profiles`:** `updated_at` and `projection_run_id` are not journaled.
  A change confined to the freshness columns (`freshness_status`,
  `source_fingerprint`, `materialized_at`, `last_source_at`) journals
  `public.entity_profiles#freshness`. Only the full entity page attaches a profile
  and shows its freshness, so only `entities/page` takes that facet into its fence.
- **`entity_tabular_contributions`:** a cached read consults a contribution only
  through `bundle_source_row_exists_sql` (a row with an entity and no relationship,
  matched on project, tenant, branch, mapping, entity and row key). Rows outside
  that shape (relationship-join rows, which a run deletes and reinserts) and the
  stamp columns (`updated_at`, `projection_run_id`, `materialization_run_id`,
  `source_materialization_id`, `source_transaction_id`) are not journaled.
- **`ontology_projection_runs`:** a run's progress and count columns are not
  journaled. Inserts, deletes and every other column are: a relationship read joins
  a bundle to its run.

Every other table, column, insert, delete and truncate journals.
The fence is NULL (compute) while the reading transaction has written an input,
and the whole cache is off while any input lacks its four triggers (checked once
a minute per process). `test_public_app_read_cache.py` records the SQL the three
reads issue and fails if they touch a table that is not journaled, and
`test_public_app_read_journal.py` checks which reads each part of a projection
rewrite moves.

**Wire behaviour.** A hit returns the stored bytes with the stored strong `ETag`
(suffixed `-gz` when sent compressed) and `private, no-cache`; `If-None-Match`
returns 304. Every response of the three reads names its outcome in
`Server-Timing: pubread;desc="hit"` (or `miss`, `uncacheable`), visible per request
in the browser's network panel and in `performance.getEntriesByType("resource")`.
Prometheus counts `lodge_public_app_read_cache_total{read,outcome}` with the same
outcomes. `LodgeAppReadsNotCached` alerts when over a quarter of an hour's reads are
`uncacheable`.

**Opening a record.** `getEntity` in an app is computed each time and writes nothing:
a saved profile would move the fence and empty every viewer's cache. No read calls a
model. A read outside an app saves the rebuilt profile and queues
`refresh_record_profile_summary`, which writes the model's summary once per change.

**Warming.** Each served read records its spec (viewer, project, parameters) per
publication in Redis (`viewer_read_specs.py`). Publishing a revision and changing a
publication's approved sources queue a warm, and `public_app_read_warm_1m` queues
one per minute for each publication read within
`LODGE_READ_CACHE_REFRESH_RECENT_SECONDS`. The `warm_public_app_reads` actor (queue
`maintenance`, one lease per publication) resolves the publication exactly as a
link does, then for up to 120 recent specs:

- maps each spec to its current identity, as the recorded viewer inside the same
  read scope. Specs a deploy or republish superseded map to the same identity; each
  read is computed once and the superseded specs are forgotten;
- takes each read kind's version once per run, before any computation (a version
  taken earlier can only label a result older, never newer);
- recomputes each read whose entry is not current, four at a time, through the same
  handler and encoder, and stops while the host is busy.

While the publication was read within the last 15 minutes, each run queues the
next one 5 seconds later, so a read whose inputs changed is recomputed seconds
after the change rather than at the next minute tick. A run with nothing to
recompute only takes each read's version. A spec whose project is no longer the
publication's or an approved source is skipped. Warmed bytes are served only after
that viewer authenticates again.

**Operating.** `read_cache_log_compaction` also compacts the journal
(`lodge_compact_public_app_read_inputs`), replacing a busy input's rows with one
newer row, which can only invalidate entries. `LODGE_READ_CACHE_ENABLED=false`
turns off both caches.
