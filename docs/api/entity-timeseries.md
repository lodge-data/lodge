# Entity time series

Lodge supports two native storage paths behind the same entity time-series read
API:

- direct observations for sparse, hand-curated, or agent-researched facts; and
- governed DataTable mappings for bulk, repeatedly refreshed, or analytically
  useful series.

Do not create a DataTable for a handful of observations. Conversely, do not
send a large recurring feed as direct corrections merely to avoid defining a
shared table.

## Append direct observations

```http
POST /api/ontology/entities/{entity_id}/timeseries/{property_name}/observations
Authorization: Bearer <token>
Content-Type: application/json
```

The caller needs `write:entities`, the project's `ontology.data.write`
capability, project access, and write access to the subject entity.

```json
{
  "project_id": "00000000-0000-4000-8000-000000000001",
  "observations": [{
    "observed_at": "2026-08-31T12:00:00Z",
    "valid_from": "2024-01-01T00:00:00Z",
    "valid_to": "2025-06-30T23:59:59Z",
    "value": "Austin, Texas",
    "value_type": "string",
    "evidence": "The cited profile states this residence interval.",
    "source_locator": {"url": "https://example.com/profile"},
    "idempotency_key": "profile-location-austin-2024"
  }]
}
```

`observed_at` is when the assertion was captured. A point observation omits
both validity bounds. An interval supplies `valid_from` and may supply
`valid_to`; omitting `valid_to` creates an open-ended interval. `valid_to`
without `valid_from` is invalid. Supported value types are `string`, `number`,
`boolean`, and `datetime`.

Each call accepts at most 400 observations. A stable `idempotency_key` makes a
retry return the existing observation; reusing that key with different content
returns 422.

## Temporal properties

A property definition on an entity type may set `"temporal": true`, and a
`lat_lon` geo binding may set `"temporal": true` for its two coordinate
properties. Every entity write (`create_entity`, `update_entity_profile`,
`update_entity_profiles_batch`, and the in-app agent's record writes) then
refuses a flat value for that property with 422. The message names the
property and shows both alternatives:

- a dated value in `properties`, written as direct observations in the same
  call:

  ```json
  {"properties": {"location": [
    {"value": "Austin, Texas", "valid_from": "2024-01-01", "valid_to": "2025-06-30"},
    {"value": "Denver, Colorado", "valid_from": "2025-07-01"}
  ]}}
  ```

  `valid_from` is required and never defaulted. `valid_to`, `observed_at`, and
  `evidence` are optional; `observed_at` defaults to the time of the write. A
  bare year or date expands to the start of the period for `valid_from` and the
  end of the period for `valid_to`, as relationship validity does. Resending
  the same dated value is reported with `created: false` rather than stored
  twice;
- the observations operation above.

The response's `stored` object lists the property names written flat and every
observation written, with its id. Values stored flat before a property became
temporal are left in place, and reads do not change. `null` for a temporal
property clears such a flat value. A temporal geo binding also gives the type
the location history a `geo_track_binding` over the same two properties would.

The entity profile displays the current dated value and an expandable history.
Use its dated edit control to append a value with supplied start and end dates.
An undated legacy value offers **Add dates**. Existing history stays intact.

Write responses also carry `hints`: when a text property value equals the
canonical name (case and whitespace aside) or id of another entity in the
project, the hint suggests a dated relationship (`create_relationship` with
`valid_from`/`valid_to`) instead. Hints never block the write.

## Read a timeline

The existing entity time-series endpoints read direct observations, DataTable
series, or their union. Responses identify the backing path with
`source_kind`: `direct`, `datatable`, or `mixed`. Direct points include
`observed_at`, `valid_from`, and `valid_to`; DataTable points leave those
fields null unless their mapping provides equivalent metadata.

An activated entity merge reads the surviving entity's own series and all
source members in the selected graph revision. Original source-reference IDs,
cache keys, timestamps, and direct evidence remain unchanged. Switching back
to an earlier revision restores its history view without a cache rebuild or
rewriting observations. Pending revisions do not change the visible history.

Range queries use interval overlap. An interval that begins before the query
window is still returned when it remains valid inside the window.

A read of a property that is defined for the entity's type, but has no points
for this entity in the requested window, returns `200` with an empty `points`
list, `point_count` 0 and `truncated` false. A player with no recorded games
therefore gets an empty game log instead of an error. A property is defined for
an entity type when an active time-series mapping in the project (on Main or
the selected branch) lists it for that type, or when any entity of that type
has a direct observation of it. In the empty response `source_kind` is
`datatable` or `direct` by that definition, `value_type` is the defined type,
and the DataTable fields are null.

A property name that is not defined for the entity's type returns `404` with
the detail `Time-series property '<name>' not found.`. A property hidden from
the caller by a property policy or marking returns the identical response, so
the two cannot be told apart. An entity the caller cannot read, including one
suppressed by object policy or a marking, returns `404` `Entity not found.`
before the property is considered, exactly as a missing entity does.

For DataTable-backed points, `source_ref_id` identifies the exact mapped source
that produced the point, including when several source refs are merged. Equal
timestamps remain separate points with their source IDs; the API does not
invent an aggregate across sources. Non-raw `minute`, `hour`, `day`, `month`,
and `year` requests bucket in the database and return at most the requested
`limit` points plus an internal truncation sentinel used to set `truncated`.

## Read projected entities and their current values together

`GET /api/ontology/entities/page` accepts `snapshot_as_of` alongside a nonempty
`fields` projection and `view=full`. The timestamp must include a timezone.
Optional `snapshot_fields` limits the temporal lookup to a subset of the
static projection; when omitted it defaults to `fields` for compatibility.
Each page item retains its static `properties` and adds `timeseries_snapshot`
with `as_of` and the requested properties' temporal `values`, including their
existing source references and observed bounds. The TypeScript SDK exposes this
as `listEntities({ fields, snapshotFields, snapshotAsOf })`.

The same option works on relationship-selected POST pages. Follow the normal
page cursor for the complete selection. This avoids a second snapshot batch for
the entities already selected by the page; it does not materialize an entire
dataset or certify season/cohort completeness. Entity and property policies,
tenant/project/branch scope, and disclosure auditing apply to both parts.
Source-read failures remain errors rather than successful empty snapshots.

`POST /api/ontology/entities/timeseries-snapshot/batch` also accepts a `cohort`
selector with `include_snapshot=false` and `history_summary`. It discovers and
aggregates up to 10,000 visible entities from complete normalized packed-series
coverage, applies entity and property policies before returning rows, and uses
a UUID cursor when another page remains. Group filters must name requested
summary grouping properties. A cohort may set `view: "summary"` when it only
needs entity identity beside the summaries; the visibility page is then reused
directly instead of reading each complete entity document again. Superseded,
retired, and purged mapping versions
remain available as provenance but never contribute live observations.
The response reports `requested_limit` and `effective_limit`; the latter shrinks
when needed to keep a page within the 250,000 summary-cell budget.
Callers that need the same aggregate for several periods may pass up to 32
named `history_summary.windows`. Each window must sit inside the request's
`start`/`end` envelope, not overlap, and remain no longer than 366 days. Lodge discovers and
authorizes the cohort once, walks the packed series once, and labels every
returned summary with its window key. The cell budget counts every requested
window, so a multi-window request cannot bypass the response bound.
Large cohort callers should set `history_summary.wire_format` to `"compact"`.
That response replaces repeated group, aggregate, property, and timestamp keys
with a self-describing schema and aligned arrays. The TypeScript SDK decodes it
back into the ordinary `TimeSeriesSummary` objects before returning to app code;
the transport optimization does not omit measurements, evidence IDs, groups, or
timestamps. The default `"objects"` format remains compatible with direct API
clients.

`"columnar"` (summary format version 3) is the densest wire and is what the
TypeScript SDK sends for `wireFormat: "compact"`. Distinct group values move to
a shared `summary_format.groups` table, and a property cell that holds exactly
one numeric observation is the bare number instead of a stats array: the
decoder expands it to `count`/`numeric_count` of 1, an empty `source_ref_ids`,
and every other requested field equal to the number. A cell with one
non-numeric observation is the bare string or boolean (`count` 1,
`numeric_count` 0, null `sum`/`mean`/`min`/`max`, `first` and `last` the value).
Absent properties are `null`; every other cell keeps the full stats array, so
the encoding is lossless. The hand-written TypeScript and Python SDKs decode
this back to the ordinary summary objects; generated clients and raw HTTP
callers receive the typed `summary_format` schema and decode with the rules above.
A cohort page may carry up to 1,000,000 cells in this format (250,000 in the
others). Clients that request `"compact"` keep receiving versions 1 and 2.
Complete cohort summaries and their source selection reuse the same
publication- and graph-revision-keyed result cache as explicit entity batches.
Categorical `group_filters` are served by a platform-managed GIN index over the
packed string-value arrays. Exact filters such as a program and season therefore
narrow source discovery before aggregation; applications do not create duplicate
entities or application-specific database indexes to obtain this fast path.
The cache key includes the entity type, normalized property and group filters,
requested window, grouping, and properties; distinct governed cohorts cannot
reuse each other's materialization. A source publication or resolution revision
therefore produces a new current namespace. Cache misses read a
source-oriented projection emitted with the normalized packed arrays: one shared
timeline and aligned typed property matrices per source. This expands each
timeline once even when an app requests many measurements. A missing or stale
projection falls back to the property-oriented packed rows, while the overlap
plan retains deterministic timestamp deduplication for owners backed by multiple
sources. Neither path creates app-specific or temporary ontology entities, and
both remain fenced by the source transaction, definition fingerprint, tenant,
project, branch, and active graph revision.

Stable cohort shapes are registered from this existing read contract and
refreshed asynchronously by the ontology worker. A complete projection is
published before its revision alias changes, so concurrent readers either see
the current complete revision or, where the caller has unrestricted project
access, the last complete revision; canonical writes
never wait for a summary rebuild. Responses include `summary_projection` with
`status` (`current`, `stale`, or `miss`), `fresh`, and the served revision when
the packed projection is used. This metadata is informational and does not
weaken the endpoint's normal tenant, project, branch, entity, or property
authorization checks. A `stale` index is explicitly the membership and measures
from the last complete materialized source revision, intersected with the
caller's current object and property policy; it is not presented as current
source state.

For callers with unrestricted project access, serving state is durable. A shape's
last complete projection is stored in
Postgres (`summary_projection_snapshots`, one row per shape, replaced on each
publish and covered by tenant row-level security and branch scope). Redis holds
only a hot copy: every entry has a TTL. When the summary keyspace reaches
`LODGE_ONTOLOGY_SUMMARY_REDIS_BUDGET_BYTES` (128 MiB), writes are skipped. When
`LODGE_ONTOLOGY_SUMMARY_PAGE_RECLAIM_ENABLED` is enabled after all cache writers
use atomic publication, idle derived page blobs are reclaimed before skipping
writes. Redis is shared with the job broker. A read that misses
Redis, or finds Redis down or full, is answered from the snapshot; Redis is
refilled when budget is available and its atomic write fits the 16 MiB limit.
A shape that has ever been built is served (with
`summary_projection.status` of `stale` while a newer revision rebuilds) however
long ago it was built and even while a data build leaves the source revision
incomputable. The registry owns the lifecycle: a shape not read for
`LODGE_ONTOLOGY_SUMMARY_IDLE_SHAPE_DAYS` (30) or whose project branch is no
longer active is collected with its snapshot, and snapshots no registry entry
names are collected once old. The periodic sweep rebuilds a registered shape read
within `LODGE_ONTOLOGY_SUMMARY_WARM_IDLE_DAYS` (one day) once its source revision
has been stable for `LODGE_ONTOLOGY_SUMMARY_REFRESH_DEBOUNCE_SECONDS` (30).
An older shape retains its snapshot and a read requests its refresh. Previously built shapes
can serve their last complete result while a new revision is built; a shape
that has never been built can still require a first build.
Reads of a current projection whose durable snapshot is already verified at the
same revision do not enqueue redundant refresh jobs. Missing or stale results
still request a refresh.

Related projection views can reuse bounded entity-visibility decisions when the
response cache proves that the result is caller-invariant and the same data and
policy fence still holds. Project access is checked on every request. Reads with
caller-dependent access, an unavailable fence, or a missing cache entry run the
normal governed visibility query.

When a project has unrelated private content, a summary can use a separate
shared cache if its ontology inputs and underlying table rows and fields are
all open. The access proof is checked on every read, and the key includes the
version of the underlying records. This cache serves only the current revision;
it never falls back to a historical result after a policy or data change.
The current open-input snapshot and its matching slices are also stored in
Postgres and remain available when Redis is evicted, full, or unavailable.
Their database policies check the current open-input proof and tenant, and the
existing branch scope applies; snapshots from other namespaces remain under the
project access policy. Ordinary
cohort reads can calculate a cache miss under the caller's own access. Partially
restricted summary inputs do not use this shared cache.

When the caller cannot aggregate any eligible owner, the projection returns an
empty result under that caller's current access. For partially restricted
inputs, a worker first verifies normalized coverage for the caller's visible
mappings; the first request may return `summary_projection_warming` while this
check runs. Subsequent requests admit source records and fields under current
access and cache only the resulting projection, keyed by its source set,
permissions, request, and data revision. A cold restricted projection is
calculated under the caller's access and is subject to the foreground
25,000-source limit. It does not reuse a previous revision after access or data
changes. A table with row-level access requirements cannot use this path:
packed series do not retain the individual row permissions needed to verify it,
so time-series reads of that source return `summary_projection_unavailable`
rather than using them. Table and mapping restrictions also apply to direct
entity reads; aggregate-only field restrictions do not hide an otherwise
readable snapshot. Direct observations and normalized sources are checked
against their source entity before histories are combined, including the
selected branch's working copy when one exists.

A shape is cold on its first read. An open-input shape can also be cold after
its source revision changes, because it serves only the current revision.
A cold unrestricted projection read registers and queues the
declared shape, then waits up to `LODGE_ONTOLOGY_SUMMARY_COLD_WAIT_SECONDS` (25)
for that build and answers from it, without running cohort discovery in the HTTP
request. If the build outlasts the wait, the response is
`503` with a `Retry-After` header and the body
`{"detail": {"code": "summary_projection_warming", "message": "...",
"retry_after_seconds": 5}}`; `code` is `summary_projection_unavailable` (no
`Retry-After`) when the project can never be cached. The 503 is documented in
the OpenAPI responses of the endpoint. The hand-written TypeScript and Python
SDKs retry the warming response, honoring the hint; they report the permanent
unavailable response without retrying. Generated clients and
raw HTTP must retry on `Retry-After` themselves. The worker walks source
references with bounded keyset pages beyond the 25,000-source foreground
limit, up to `LODGE_ONTOLOGY_SUMMARY_PROJECTION_MAX_SOURCES` (100,000 by
default). A larger shape fails its build rather than returning a partial
summary. Once a complete index exists, the same API call serves it;
while a newer revision is rebuilding, the last complete index remains eligible
under the caller's current authorization policy.

Small group filters can use a bounded indexed candidate lookup. It applies the
same tenant, record, held-record, and field visibility rules as the normal read;
full worker pages can first narrow candidates by the anchor's observation window,
with or without group filters, and intersect any group fields in a batch. Large
candidate sets are read in source order, continuing past candidates rejected by
the complete read. That
read still checks the current branch, freshness, and authorization. If the
installed policies or caller privileges differ from the reviewed policy model,
the candidate seed exceeds its bound, or the transaction uses a stronger snapshot
isolation level, the lookup falls back to the ordinary row-secured query. A
candidate bound never truncates results.

Background system workers use an invoker-only lookup in the private database
schema. Application roles cannot access that schema; request-time reads use the
guarded lookup and the ordinary row-secured fallback.

A cohort read that only narrows a broader registered shape is answered from
that shape instead of building one of its own. Every distinct set of group
filters is its own shape, so one program of a season (`sp_team_id` plus
`sp_season`) is cold on its first visit and, with thousands of programs, keeps
evicting its siblings from the 1,024-shape registry, although the season-wide
shape already holds every row it needs. A read is served from a registered shape
when both have the same tenant, project, branch, entity type, entity property
filters, window span, windows, anchor, grouping, timestamp mode and source-ref
setting, neither is an aggregate projection, the registered shape's group filters
restrict only dimensions the read also restricts (to at least the values the read
asks for), the read's properties are a subset of the shape's and still include the
anchor and every grouping property, and the read's value fields are a subset of the
shape's (or the shape keeps every field). The read then receives the shape's rows
whose group values match its filters, cut to its properties and value fields; it is
neither registered nor built, and the shape that answered is counted as read so it
is not collected as idle. The rows are only a packed projection: current object,
property and marking policy is applied to them afterwards exactly as for the read's
own projection, and the `summary_projection` metadata reports the answering shape's
revision (`stale` while it rebuilds). When no shape qualifies, the read registers
and builds its own shape as before.

The rows equal the ones the read's own build would produce except when one owner
has a source that does not match the read's filters and shares a timestamp with one
that does. The read's own build aggregates only the matching sources; the broader
shape aligns all of the owner's sources on timestamp (the lowest source id supplies
each property), so that row reflects both sources, as the unfiltered cohort reports
it.

Lookup does not scan the registry: a registered shape is indexed in Redis by its
family and by the set of dimensions it filters, so a read opens one small hash for
each subset of its own filter dimensions. A shape holding at least 20,000
property-by-owner cells is also stored split by its first grouping dimension that
its own filters leave open (`summary_projection_partitions`, one slice per value,
replaced as a unit each time the shape republishes and collected with its snapshot).
A read that restricts that dimension fetches and decodes only the slices it names
(milliseconds) instead of decoding the whole snapshot (hundreds of milliseconds for
a season-wide cohort). A read that does not restrict it, a shape whose slices are
older than its snapshot, and a shape not yet sliced (built before slices existed;
the refresh sweep converges them) are answered by filtering the whole snapshot. A
shape with more than 20,000 distinct values of that dimension stays unsliced.

The background worker admits at most
`LODGE_ONTOLOGY_SUMMARY_PROJECTION_MAX_SOURCES` distinct source references per
shape (100,000 by default). Operators can raise that explicit resource bound
for larger governed deployments; exceeding it fails the refresh and preserves
the last complete projection instead of publishing a partial result or risking
worker exhaustion.

For a compact startup/index read, add a declarative `projection` to
`history_summary`:

```json
{
  "measures": [
    "entity_count",
    "window_entity_count",
    "group_count",
    "observation_count",
    "group_change_count"
  ]
}
```

The response contains no entity rows and returns `summary_index` with the
requested measures, per-window counts, and available window keys. The index is
materialized beside the complete projection, is revision-keyed, and applies
the caller's entity policy before counting. `group_change_count` is the number
of visible owner/window transitions whose declared group set changed; it is an
observed aggregate, not an inferred business event. The existing TypeScript
and Python SDK summary methods pass this optional declaration through unchanged
and expose the compact response.

### Transitions

`projection.transitions` answers churn questions (roster turnover, account
switching, asset reassignment) from the same materialized cohort: which
entities moved to another group along one `group_by` dimension between
consecutive requested windows, which stayed, which arrived and which departed.
It needs no new entity type or mapping. `measures` may be omitted when
`transitions` is present.

```json
{
  "transitions": {
    "dimension": "team_id",
    "sequence": {"start": "first_game", "end": "last_game"},
    "values": ["position", "class_year", "minutes_share"],
    "order_by": "start",
    "count_by": [
      {"field": "position"},
      {"field": "minutes_share", "bins": [{"key": "low", "lt": 0.1}, {"key": "high"}]},
      {
        "field": "minutes_share",
        "change": true,
        "bins": [
          {"key": "shrank", "lte": -0.02},
          {"key": "grew", "gte": 0.02},
          {"key": "steady"}
        ]
      }
    ],
    "rows": "moves",
    "limit": 10000,
    "cursor": null
  }
}
```

Rules, all refused with a 422 and the reason when broken: at least two
`windows`, listed in ascending start order; `dimension` is one of `group_by`;
`dimension`, `values` and both `sequence` properties are in `property_names`;
`value_fields`, when given, includes `last` (and `first` with a `sequence`);
without a `sequence`, `timestamp_mode` is `bounds` or `all`; `count_by` fields
are the dimension or one of `values`; a `change` dimension has `bins`; bin keys
are unique and every bin contains at least one value; `limit` is 1-25,000;
`cursor` is a `next_cursor` passed back unchanged.

Definitions:

- A **membership** is one summary row of an entity in a window: its dimension
  value, its bounds (the first observed `sequence.start` value and the last
  observed `sequence.end` value, or the first and last observation timestamps
  without a `sequence`) and its carried `values` (a `group_by` property's group
  value, otherwise its last observed value).
- **Tie-breaking.** An entity's memberships in one window are ordered by start,
  then end, then the dimension value (`order_by: "start"`), or by end, then
  start, then the dimension value (`order_by: "end"`). A missing bound (null or
  an empty string) sorts first, numbers before strings, strings by code point.
  Between windows N-1 and N the entity is compared by its **last** membership
  in N-1 and its **first** in N. An entity that played for two teams in one
  season is therefore compared by where it finished that season (by latest
  start, or by latest end with `order_by: "end"`) and where it began the next.
- **Outcomes.** In both windows: `moved` (different group), `stayed` (same
  group), or `unsequenced` when the earlier membership's end is missing, not
  comparable with, or not strictly before the later one's start; an
  unsequenced pair is neither a move nor a stay. In N-1 only: `departed`. In N
  only: `arrived`. Consecutive memberships inside one window with different
  groups and sequenced bounds are within-window moves.
- **Counts.** `counts` rows are `[pair_index, keys, present, moved, stayed,
  departed, unsequenced]`, keyed by `count_by` evaluated on each entity's
  membership in the pair's earlier window; `present` is every entity in that
  window. `membership_counts` rows are `[window_index, keys, memberships,
  entities]` over every membership. A bin key is the first bin that contains
  the value (bounds `gt`, `gte`, `lt`, `lte`; a bin without bounds takes every
  number); a non-numeric or missing value has a null key. A `change` key bins
  the membership's value minus the entity's last membership value in the
  preceding requested window. A grouping that produces more than 50,000
  distinct tuples is refused rather than truncated.
- **Rows.** `rows: "moves"` (the default) returns moved pairs and
  within-window moves; `"all"` adds stays and unsequenced pairs; `"none"`
  returns counts only. Each row follows `row_columns`: `[entity_id, name,
  from_window, to_window, outcome, from_group, to_group, from_values,
  to_values, prior_values]`, where windows index `windows`, value lists align
  with `values`, and `prior_values` is the entity's last membership in the
  window before `from_window` (null when that window was not requested or held
  none). Rows are ordered by `(to_window, from_window, entity_id, position)`
  and paged: `row_count` is the total, and `has_more`/`next_cursor` continue
  the read. No row is ever dropped.

Only `dimension`, `sequence` and `values` identify the materialized shape;
`order_by`, `count_by`, `rows`, `limit` and `cursor` are applied when the
read renders, so every page and every grouping of one shape is served from
one build. Governance is the cohort projection's: object policy, markings,
subject scope and the caller's branch apply before anything is counted, and an
entity contributes only when every property the transition reads is readable
to the caller, so a withheld value never surfaces through a count or a row.
The disclosure record carries `transition_rows`, and the response is served
from the read cache under the same data-version and summary-revision fence as
any projection read.
For a caller-invariant projection without history or a snapshot, `as_of` is
reported for the individual request; it does not change the requested summary
windows. Equivalent renderings can therefore be reused across timestamps while
the data and access fences remain current. Each read is recorded for its caller.

To measure an actual deployment, provide the exact generic request body to
`scripts/benchmark-summary-projection.py`; it reports cold and immediately
repeated warm latency, HTTP payload bytes, projection freshness, and the
returned index. It never embeds a project or tenant identifier.

Explicit entity-id summary batches use the same normalized packed-series
aggregation. Owners with a matching direct observation in the requested window
remain on the authoritative direct/legacy history path, while unaffected
owners stay on the cache/matrix path. A valid owner with no observations is
returned as an empty summary and, when a normalized revision-fenced cache
namespace exists, that empty result is cached as a hit, so it does not trigger
a full history read on the next request.

## Explain a current property

`GET /api/ontology/entities/{entity_id}/properties/{property_name}/provenance`
merges physical property evidence with virtual records from accepted tabular
outputs. Row-mode mappings retain one source row rather than duplicating an
evidence row for each property. Scalar records preserve that row's original
producing run and transaction, including unchanged evidence reused by a later
successful run. `source.column_types` retains the pinned transaction schema;
`value_type` describes the mapped JSON value, so normalized dates remain strings
while their source DATE or TIMESTAMP type stays available.

Time-series properties return one `source_set` record per certified identity
bucket. Its source locator pins the DataTable transaction, identity filter,
value column and timestamp column. `derivation` describes the current shadow's
reduction, missing-value rules and timestamp-tie behavior. The set represents
all eligible observations, not one physical row. Its point count is explicitly
lazy; requesting property evidence does not scan the entire source history or
certify that the derived filtering index is complete.

Records use stable keyset pagination with `limit` and `cursor`. Physical records
and virtual records for the same exact source are deduplicated. A cached profile
count is not reported as an exact total when virtual sources are present.
Property policies redact the complete evidence record, including source IDs,
filters and derivation metadata.

For a `source_set`, pass all three fields from its `timeline` object to the
existing timeline endpoint: `source_ref_id`, `materialization_run_id`, and
`transaction_id`, together with `start`, `end`, and the usual `limit` and
`granularity`. This reads that source alone at its accepted snapshot and uses
the snapshot's schema. Equal timestamps retain their separate observations.
The reader rejects incomplete pins and returns 410 if the source publication
has been superseded or its snapshot is unavailable. Uncertified property
evidence returns 422 instead of falling back to an unpinned live table.

Single-property native Parquet reads acquire only the timestamp, value, and
identity columns through the configured storage provider's authenticated byte
ranges. Position deletes are applied before the existing SQL window and
identity filters, so historical snapshots retain their original row positions.
Files that predate a selected column contribute NULL through the normal union.
Legacy encryption envelopes use full authenticated acquisition when random
access is unavailable. This reduces transferred and decoded data for wide
sources; provider request latency and file count still affect response time.

## Packed live-read cache

Relationships without explicit validity columns use each time-series observation
as an instant: `valid_from` equals `valid_to`, including date and year inputs.
Native and row-based materialization apply the same rule. Explicit validity
columns retain interval semantics, including the end of a date or year for an
upper bound. Repeated relationships can merge their observed bounds; these
bounds describe source observations, not inferred transfer or membership dates.

Live scalar timelines use packed timestamp/value arrays when every selected
source has a fresh cache. Freshness requires the current DataTable transaction,
source update timestamp, and (for normalized sources) the published definition
fingerprint. Partial coverage falls back to the source query. Evidence-pinned
historical reads continue to use their explicit source snapshot.

References from different mapping versions can reuse a fresh cache when they
select the same entity, property, DataTable, timestamp/value columns, value type,
and identity filter in the same tenant, project, and branch. The cache must also
be at least as recent as the requesting reference. Each reference keeps its own
provenance and source count; an equivalent uncached reference does not trigger
another source scan. Different identities or scopes still require their own data.

Operators can populate existing mappings with:

```bash
python -m backend.scripts.backfills.backfill_timeseries_cache \
  --project-id PROJECT_UUID --branch-id BRANCH_UUID --mapping-id MAPPING_UUID
```

Omit `--mapping-id` to process all mappings in that project and exact branch;
omit `--branch-id` for the main branch. `--dry-run` lists targets without writes.
The command commits bounded pages and prints checked buckets, written cache
rows, and elapsed time. Restart the same command after interruption: fresh
pages are reused, and a fully cached unchanged mapping avoids acquiring the
source data. A changed source transaction requires rebuilding its cache.
The source scan is file-backed; the shared sorting index still scales with
source row count. Failed mappings produce a nonzero exit status.

Materialization uses the same builder after publishing time-series sources.
Worker runs persist source-acquisition, grouping, and cache-page progress through
the existing materialization status. These checkpoints also check cancellation
and lease ownership. Published parent outputs and completed cache pages commit
through the worker's fenced phase boundary; retries reuse fresh cache pages.
Cache failures fail the worker run instead of reporting successful completion.
Transactional callers retain savepoint isolation and source fallback on cache
failure. The builder assembles one value column at a time and reuses it across
bounded groups of sources, avoiding repeated full-column copies per series.

## Saved links after resolution

Relationship timelines, time-series discovery, property history, and network value snapshots accept saved
links to merged members. They follow the selected branch's active graph revision
to the live canonical entity and combine its contributing sources through the
existing caches. Source reference IDs and histories remain intact; rolling back
the revision restores each original entity's history.

The caller must be allowed to read both the saved source and the resolved entity.
Links cannot cross projects, tenants, or branches. Ordinary archived entities and
merged links whose canonical entity is archived still return 404. Property reads
and snapshots identify the canonical entity in their response.
