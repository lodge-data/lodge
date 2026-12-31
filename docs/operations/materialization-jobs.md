# Run-to-completion materialization workers

Short loads of small tables do not use this Job: an always-on worker runs them
from `quick_materialization` ([general-worker-jobs.md](general-worker-jobs.md)).

The materialization Job consumes up to ten `tabular_materialization` work
deliveries sequentially using the normal Dramatiq actor and middleware. It
starts another delivery only within a five-minute reuse window, avoiding a new
container start for each short mapping. The count and time bounds are checked
between deliveries; a long actor is allowed to finish and then the execution
exits. An empty execution exits after 30 seconds without a ready message.
The scheduler publishes a short-lived capacity signal for ready deliveries so
Azure can start another execution when a long-running execution is already
busy. Idle and starting workers report or reserve their available slot; the
signal respects the materialization rollout pause and the four-execution
ceiling. It contains no broker messages and expires if the scheduler stops.
Failures, skipped deliveries and interruption end the execution. Each run keeps
its own lease, progress and cancellation controls. General and resolution Jobs
retain a single work delivery per execution. Worker concurrency and allocation
are unchanged.

The dedicated Job allocates 4 CPU and 8 GiB and sets
`LODGE_MATERIALIZATION_WORKER_MEMORY_MIB=8192`. Both Bicep provisioning and the
image release helper enforce this Job-only setting; API and shared-worker
defaults remain unchanged. Native admission subtracts the configured 768 MiB
reserve, honors a smaller detected cgroup ceiling, and charges the larger of
process RSS and total cgroup usage. File-cache pages remain charged. Numeric
`runtime.native_memory_admission_*` telemetry records the configured and detected
limits, RSS, cgroup usage and cache, reserve, charged bytes, and admitted headroom,
including when admission fails before DuckDB opens.

Freed memory is returned to the kernel before each admission, when a native
store closes, and after every worker message: Arrow's pool releases unused
segments and glibc `malloc_trim(0)` returns free arena pages. Without this an
idle worker process kept the heap of its largest past job and every later admission charged it. The trim costs
about 2 ms (`backend/core/ops/native_memory.py`). `MALLOC_ARENA_MAX` is left at the glibc default: once trimming runs
it made no measurable memory difference and slowed the native benchmark by
about 3%.

Materialization producers can defer broker offers while their consumer is
paused for a rollout. `LODGE_MATERIALIZATION_DISPATCH_ROLLOUT_FENCE` names that
consumer's admission fence; local mode defaults to empty, and external Compose
producers and Azure worker release templates use `lodge-materialization-job`,
which the Job release helper also sets on the Job template. The Job is outside
the fleet's `lodge-batch-workers` fence on purpose: its template is released
before the fleet pause and executions keep their image, so sharing that fence
only held queued materializations behind the general/resolution drain. No
deployer pauses the Job fence; pause it explicitly with
`python -m backend.core.ops.queue_admission acquire --fence lodge-materialization-job`
before a Job template rollback. Fleet lanes keep the fleet fence for their own
admission and target the Job fence only as producers. This producer setting
does not install consumer admission middleware or pause unrelated queues.

A deferred run stays queued with “Waiting for worker update” in its blocked
reason. Its existing dispatch reservation expires normally, and normal run
recovery offers it after the pause clears. Deferral does not reset the deadline,
consume an attempt, or clear a cancellation request. Redis admission failures
leave the reservation recoverable. Messages already queued, or offered just
before a pause begins, still use the worker's atomic admission and durable
requeue path; this preflight does not eliminate every cold start during rollout.

The application run record remains authoritative for materialization success,
failure, cancellation, progress, and recovery. A successful Azure execution
means the broker delivery finished; it does not prove that property indexing,
relationship persistence, or graph projection completed. Reconcile those child
operations separately before reporting end-to-end success.

Detached property-index actors hold a deployment drain lease from successful
claim through work and terminal-state persistence. Normal deployments wait for
these jobs rather than restarting their worker during an uncommitted page.
The existing fenced run lease, cancellation, and crash recovery remain the
authority for execution; the drain lease only coordinates deployment.

New successful tabular runs with a detached property-index child retain their
normal completion audit event and record `graph_refresh_after_property_index` in
the parent's operational execution options. Graph dispatch waits for that exact
child to complete successfully, including graph requests coalesced by reader
polls or retries. The child's fenced completion transaction queues the graph and
marks the dependency enqueued atomically. An enqueue error rolls both changes
back, allowing normal child recovery to retry without losing the refresh.
Failed or cancelled children retain the waiting marker.
An exception applies after the mapping's output purge has completed: an exact,
current terminal child no longer blocks graph removal of those outputs. The
waiting marker remains as audit evidence; no typed-property coverage is claimed.
Active children and mismatched dependency scopes still block dispatch.
A newer successful run
of the same mapping and exact tenant/project/branch assumes refresh responsibility
and records the prior dependency as superseded. Runs without a detached child
queue the graph immediately; historical unmarked runs retain their behavior.
This sequencing reduces competing database work; typed properties are not an
input required to compute graph topology or graph freshness. The operational
marker is excluded from unchanged-materialization input comparisons.

The mapping run UI shows `Property indexing failed` or `Property indexing
cancelled` for these child terminal states. Inspect the parent execution options
and its `property_index` record through the run API to identify the exact waiting
dependency. A successful child retry releases that wait; a new successful mapping
run can supersede it. Parent completion alone does not mean the graph refreshed.

The table mapping list restores an existing run after navigation or reload,
without scheduling another materialization. While a detached property index is
active, its committed count and total appear separately from the parent's source
row count, and Cancel remains available. Cancellation uses the existing parent
run endpoint to request cancellation of its current child. Read and cancellation
failures remain visible and retryable; polling stops when the run is terminal
or the mapping leaves the page.

Typed-property reconciliation reads existing rows in bounded entity chunks.
Detached indexing checkpoints at most 500 entities when a selected page includes
existing values; entirely new pages retain their 10,000-entity bulk insert size.
The checkpoint takes an ordered prefix and advances the cursor only after the
existing commit fence. A retry therefore retains committed prefixes without
claiming that in-flight SQL rows are durable. Candidate selection remains bounded
to 10,000 entities, so mixed pages may repeat classification reads; this trades
extra bounded reads for smaller transactions and less replay after interruption.
An individual high-cardinality entity can still take substantial time to index.
Missing values use direct COPY inside a savepoint; a concurrent unique-key insert
rolls back only that COPY and uses the existing delta upsert to reconcile the
requested value. Existing changed values retain the delta upsert, unchanged
values retain their physical row and timestamp, and removed properties retain
the normal deletion path. Page commits, lease fences, cancellation probes and
retry cursors remain authoritative; the COPY does not commit independently.
Telemetry records this work as `insert_parsed`, with statement rows separate
from committed rows; a rolled-back COPY reports a failed operation and no
committed rows.

Before changing the Job template to an image that requires new model columns,
verify its schema migrations have completed. Publishing an image is not proof
that the database is ready. While an in-flight run delays application rollout,
keep the Job template on a schema-compatible image; update it after migration
and leave the existing execution on its original image.

The run's `rows_processed` counts committed source rows and never falls back
when a batch stage starts or a verified cursor resumes. If missing or invalid
resume evidence forces a new generation, its committed count explicitly resets
to zero before replay. A valid cursor restores its exact committed prefix,
even if the previous progress publication failed. `rows_total` comes from source
preparation and the batch writer, not claim, entity, or cleanup batch sizes.
Preparation can advance `work_units_done` without completing source rows. Stage
work units and heartbeat timestamps continue through preparation, persistence,
and closeout; reaching the source-row total does not make the run terminal.

The run inspector uses `phase_progress` for the current operation's count and
optional total. An unknown total has no percentage; source-row completion is
reported separately. Phase snapshots share the existing throttled, lease-fenced
progress transaction and cannot overwrite execution options or resume cursors.
A new claim clears the previous attempt's phase snapshot and starts a new phase
clock. Per-step elapsed times cover the current attempt, including repeated
visits to the same step. The inspector distinguishes elapsed phase time, time
since actual work advanced, and worker heartbeat age. Developer timing details
show every measured operation; nested durations overlap and must not be summed.

## Incremental materialization and verification

A source append or upsert can reuse a completed mapping as its baseline when
the mapping version, schema, branch, tenant, execution policy, and relationship
dependencies still match. The worker proves transaction ancestry and stages
complete before/after evidence before writing ontology outputs. New identities
from a pure append need only their appended rows. Updates, deletions, and new
observations of existing identities recompute all current observations for the
affected identities; unaffected output facts remain intact.

When only relationship dependencies change, a completed baseline with the same
source and mapping can certify entity reuse. The worker still traverses the
source to refresh relationships, but validates existing contributions in bounded
batches and avoids rewriting unchanged entities, contributions, and identifier
claims. The run records `entity_baseline_run_id`. A forced rebuild disables this
reuse as well as source-delta selection.

Full reconciliation also compares compiled entity, contribution, and identifier
claim values against their stored counterparts in bounded batches. Exact matches
skip the persistent payload writers while retaining current-run observation keys.
This allows a fresh run to reuse surviving entity work after a failed attempt and
scratch reclamation, without treating the failed attempt as a completed baseline.
Missing, modified, revoked, or duplicate evidence takes the normal repair path.
`unchanged_outputs.*.compare` and `unchanged_outputs.*.skipped` report comparison
work and skipped payloads. Forced rebuilds bypass these comparisons.

An intervening attempted run invalidates either baseline because it may have
partially changed outputs. A pristine queued request does not. Incremental
cleanup captures the affected entities and exact source references before any
output changes; a persisted count certificate detects lost scratch on recovery
and selects full reconciliation rather than leaving stale evidence behind.

The run's `execution_options.input_delta` records the baseline, source
transactions, selection mode, changed-row counts, selected work count, and
change-reader resource measurements. `decoded_change_rows` counts change
evidence decoding, not additional current-snapshot scans. Schema acquisition may
download the first compressed source file to read its footer; it does not decode
that file's historical rows. Progress and run work counts describe the selected
input. Time-series coverage counts describe all surviving mapping references.

Completion metadata contains a `verification_basis` linking the new source
snapshot to its baseline. This evidence becomes effective only when the named
run has status `completed`; its `completed_at` is the verification time.
Unchanged facts retain their content, original provenance, and last-changed
timestamps. A failed or partially successful attempt does not verify the whole
mapping. No entity-wide timestamp update is needed to carry valid facts forward.

Queued runs read and attribute evidence to their pinned source transaction, even
if ingestion advances the table before execution. Historical schema validation
and source-materialization lineage use that same transaction; completion does
not claim that the newer table head was verified.

When reconciliation reads a row from a newer snapshot, its contribution and
property evidence advance to that consumed source transaction even if the value
is unchanged. Rerunning against the same snapshot preserves unchanged evidence
rows. This differs from incremental carry-forward: rows that were not reread
retain their original provenance and use the completed verification basis above.

Missing history, unsupported change evidence, schema or mapping changes,
uncertified compaction, internal-row identities, enabled global inference, or
insufficient incremental scratch capacity select full reconciliation explicitly.
Source replacement and Iceberg upsert currently require that full path. A saved
full-run decision remains full on retry; preparation and row cursors also pin
the exact input selection so an incompatible cursor cannot skip source rows.

`force_rebuild` persists as execution intent and disables incremental selection.
A pristine queued request can be upgraded to a rebuild. Requesting a rebuild
while weaker work has already started returns HTTP 409; finish or cancel that
run before submitting the rebuild. Repeating an already-forced active request
remains idempotent.

Every run records `execution_options.mapping_content_fingerprint`, a SHA-256
of the mapping configuration it materialized (the value time-series cache
certificates already use), stamped at enqueue and again at each claim. A prior
run that recorded one is compared by content: when only the mapping's
`updated_at` moved (a merge, a rename, an approval), it can still skip as
current, extend as an incremental baseline or certify entity reuse; a
configuration change fails closed even if `updated_at` did not move. A run
recorded before the fingerprint existed keeps the `completed_at >= updated_at`
rule. Every other check (schema fingerprint, source ancestry, semantic options,
relationship dependency pins, intervening attempts) is unchanged. A claim that
adds the first fingerprint to a run queued earlier keeps its committed row
prefix; a claim that finds a different fingerprint replays the prefix. An output
repair records the fingerprint of the configuration it wrote. Relationship
dependency pins still include each target mapping's `updated_at`.

The trigger kind names who asked (a sensor, the freshness sweep, a person, a
pipeline); it is not an input of the output, so a run may skip as current or
extend a baseline another trigger produced. Typed-coverage certificates still
hash it, so a baseline with another trigger is compared as if the new run had
the baseline's.

### Scheduled refresh and automatic repair

The freshness sweep (`materialization/freshness.py`) queues a mapping whose
latest run is stale, failed or missing. It does not force a rebuild: the
certified baseline chooses between skip, delta and full reconciliation, and a
refresh keeps `include_inferred_relationships` of the output it refreshes (a
mapping that never completed gets inferred relationships). What the sweep
records in `materialization_context` about why it queued the run is an
observation, not a semantic input.

The sweep does not automatically run mappings on model prediction tables, or
mappings marked with a prediction template or prediction input. Stale mappings
that depend on them also wait. Run their model pipeline explicitly so its
snapshot and identity checks are applied. The refresh plan reports both groups;
a direct manual materialization does not itself add a pipeline identity guard.

A failed scheduled run with something to repair (a stale schema pin, a
row/fact identity) gets one forced successor (`automatic_repair.py`). Repair
stops, and the failed run records why in `execution_options.automatic_repair`,
after a capacity-class failure (native memory, DuckDB out of memory, scratch
capacity) or after `MAX_AUTOMATIC_REPAIRS` (2) repairs in a row failed on the
same source transaction. The sweep also holds a mapping whose latest run failed
for capacity (`needs_operator` in the sweep result) until an operator fixes the
cause and runs it; another attempt on the same worker fails the same way and
loads the database while it does.

### Unchanged source rows keep the last load

A pipeline that rewrites a table on a schedule gives every mapping on it a new
source transaction, even when the rows a mapping reads are the same. Before an
automatic run reads its input, `materialization/unchanged_input.py` digests
exactly the rows its full read would see: the mapping's row filter over the
run's source transaction, in order, every column the read exposes, each value
with its type. `__row_id` counts only when the mapping's identity uses it.

The run records the digest in `execution_options.input_digest`, which stays on
the server: the run read leaves it out, since it would let a reader confirm a
guess about the rows of a small table. When it equals
the digest of the mapping's last completed load on the same branch, and that
load had no failed rows, the mapping and the source schema have not changed,
the relationship semantics are current, no attempt failed in between, every
relationship target's latest run completed and the output semantics
(dependency fingerprint included) are unchanged, the run completes at once.
It copies the counts of that load and records it in
`execution_options.unchanged_input_of` (`run_id` and `source_transaction_id`
of the load that wrote the results; a chain of kept runs names the original).
The run read API returns it as `unchanged_input_of_run_id`, and the run
progress shows "No changes in its source rows: kept the last load's results".

A kept run writes nothing to the graph: no contributions, no property index
run, no graph refresh and no branch promotion. Source-row evidence keeps
pointing at the kept load's transaction, whose rows are identical and stay
readable. The run's source transaction is still the new one, so freshness and
pipeline steps treat the mapping as current. Dependents see a kept run through
`relationship_dependency_fingerprint` as the load it kept, so a dependent does
not reload because its target only carried forward; it does reload when its
target really loaded. Queue estimates leave kept runs out of their history.

These always load: a person's request (manual trigger), `force_rebuild`,
`include_inferred_relationships`, a relationship refresh, a cache repair, an
input delta, a retried attempt and a run with a resume cursor. A relationship
refresh, a time-series mapping (its cache proof names its source transaction)
and a run whose filtered input exceeds
`materialization_unchanged_input_max_rows` (250,000; 0 turns the comparison
off, and past it the second read would cost more than it saves) do not
compute a digest at all, so the run after one of them also loads.

### Pausing a mapping's automatic runs

A mapping whose run keeps failing with a transient error (a statement timeout,
for example) is retried by the sweep with its doubling wait, and again by every
source sync, and each retry holds the shared materialization slot. To stop that
without retiring the mapping, an operator pauses it:
`POST /api/ontology/tabular/mappings/{mapping_id}/pause` (public operation
`pause_tabular_mapping`; agent action `pause_table_mapping`; in the mapping view,
**Pause automatic runs**). `POST .../resume` (`resume_tabular_mapping`,
`resume_table_mapping`, **Resume automatic runs**) turns automatic runs back on.
Both require `tenant.ontology.manage`, return the mapping, and are idempotent:
repeating one that is already in effect changes nothing and records nothing.

While `automatic_refresh_paused_at` is set:

- every non-manual enqueue is refused in
  `require_automatic_refresh_allowed`: the freshness sweep (the plan lists the
  mapping under `paused_mapping_ids_not_auto_refreshed` and runs no schema or
  identity repair for it), source-sync triggers (the `tabular_ontology` asset
  returns `skipped` with reason `automatic_refresh_held`), pipeline steps (the
  step fails with the pause as its reason) and the worker's automatic repair;
- pausing cancels the mapping's queued automatic runs. They record no
  `cancel_requested_at`, so they do not become an operator-cancellation hold
  after resume. Queued manual runs stay queued, and a running run finishes.
  Pausing takes the mapping's admission lock (`lock_mapping_admission`), the
  same lock every enqueue holds, and the gate re-reads the pause under it, so
  an automatic enqueue already in flight is either cancelled by the pause or
  refused after it;
- a manual materialization (`materialize_tabular_mapping`, **Materialize now**)
  still runs, and the mapping stays active: its outputs remain and relationship
  lookups still resolve against it;
- the project freshness overview counts it in `paused_mappings` and marks its
  detail row `automatic_refresh_paused`.

The pause survives edits: approving a new version of a paused mapping creates
that version paused, so only resuming turns automatic runs back on. Pause and
resume record `ontology.tabular.mapping.automatic_refresh_paused` and
`ontology.tabular.mapping.automatic_refresh_resumed` domain events naming the
actor and any cancelled runs. Deleting the user who paused a mapping keeps the
pause and clears `automatic_refresh_paused_by`. Inside a project branch, pausing a Main mapping
pauses the branch's own copy, as retirement does; Main keeps its setting until
the branch merges.

A failed or cancelled attempt carrying `execution_options.superseded_attempt`
no longer invalidates the baseline before it, and latest-run lookups skip it.
Only `backend/scripts/repairs/repair_merged_materialization_baselines.py` writes it,
after probing that no contribution, property provenance, projected entity or
committed output batch references the attempt.

### Entity resolution after a refresh

A materialization that creates or changes entities of a world-stratum type
with a runnable resolution contract writes a pending resolution request in its
completion transaction and records the outcome in its projection run's
`entity_resolution` stage (enqueued, coalesced, or skipped with a reason).
After the terminal commit the worker promotes the request to a queued
resolution run and offers it to the resolution queue. Resolution itself runs
on the resolution Job and never occupies the materialization Job. A
relationship refresh writes no entities and requests nothing. See
`docs/architecture/entity-resolution-runtime.md`, "Automatic runs after source refreshes".

## Relationship refresh

`POST /ontology/tabular/mappings/{id}/materialize` with
`{"relationship_refresh": true}` (agent tool: `materialize_table_mapping` with
`relationship_refresh`) re-resolves a mapping's relationships without
rewriting anything else. Use it when a relationship's *targets* changed but the
mapping's own source and configuration did not: a target mapping was
rematerialized, or a merge repair returned target contributions to Main. A
full rebuild picks up the same change but rewrites every entity, claim,
time-series ref and edge (hours for a large
time-series mapping); the refresh writes only what is missing.

- Admission (`async_runs.enqueue_materialization_run`): the latest run must be
  completed with no row failures, on the current source transaction, mapping
  content and schema (otherwise materialize normally). A failed or cancelled
  run that never opened its projection run wrote no output (every output write
  carries that projection's id and commits with or after it) and is passed
  over: a rebuild that ran out of memory preparing rows, or a queued run that
  was cancelled, does not force a full rebuild. A failed or cancelled
  refresh is retried against its own parent. Cannot be combined with
  `force_rebuild`, cache repair or inferred relationships. Main mappings only.
- Refused up front, before any write (`relationship_refresh_refusal`):
  join-table, self-referential and placeholder-creating relationships,
  semantic fact lifts, and mappings with bundled relationship outputs.
- Execution (`materialization/core.py` -> `_refresh_relationships`): every
  source row resolves to the parent run's entity through its tabular
  contribution and runs the regular relationship pass. An edge whose evidence
  (generic contribution or compact assertion) is already stored is observed and
  left untouched; a missing edge or evidence row is written exactly as a full
  run writes it; a stored edge only ever widens. Relationship cleanup then
  removes this mapping's outputs the source no longer produces. Entities,
  claims, property values, provenance and time-series outputs are untouched.
- Certification: `output_parent_run_id` names the parent and the parent's
  cache-completion, identity and property-index proofs carry over;
  `execution_options.relationship_refresh` records its parent and the
  relationship evidence and edges it deleted. Interrupted refreshes do not resume; the next one finds what
  the interrupted one wrote already present.

## Resource and execution contract

- Consumption workload profile in the existing environment.
- One container with 4 vCPU and 8 GiB, no dedicated or permanently idle worker.
- Event trigger with zero minimum executions, at most four concurrent
  executions (converged by every release), and one replica per execution. Concurrent runs
  belong to different projects: fair turns and project admission still decide
  which run each execution takes, and one tenant holds at most three of the
  four (see the tenant share under "Fair turns across tenants").
- No Azure replica retries; the persisted Lodge run lifecycle owns recovery.
- Existing tenant, branch, actor, identity, storage, database, and Redis settings.
- `LODGE_WORKER_QUEUES=tabular_materialization`; one actor thread.
- Eleven database connections per process cover system work, the principal pool,
  control transactions, progress, heartbeats and the two vector pool owners.
  `LODGE_WORKER_DATABASE_POOL_SIZE=2` with zero overflow bounds each SQL pool
  at two connections. Heartbeat and progress pools each require two; control
  uses one; the actor and durable loop each own one vector connection. This
  leaves one SQL side-write slot for bundle overlap and one typed-value insert
  shard while preserving a principal connection for nested authorization.
- Every release writes the lane's full reviewed environment (pools, connection
  budget, queues) onto the Job. Tests validate the actual rendered templates with the worker's
  startup guard and keep Bicep provisioning in parity. General workers use a
  32-connection budget for eight threads; resolution retains its three-slot SQL
  pools and thirteen-connection budget. Each budget times its Job's
  `max_executions` must fit PostgreSQL beside the VM; the topology file records
  that arithmetic. A budget or ceiling increase requires current PostgreSQL
  connection and reserved-slot evidence plus the fleet's maximum pool demand.
- The VM worker must not consume `tabular_materialization`: the VM's 4 GiB
  worker taking large runs is what hid the failing Job. On Azure consumption
  hosts `docker-compose.external.yml` pins the VM worker's queue list, so
  `.env` cannot add it.
- Recovery renews an expired dispatch reservation without sending when the
  run's previous offer is still undelivered (queued, delayed, or held by a
  worker), read from the broker by `backend/core/runtime/pending_offers.py`
  through each run kind's `offer_actor`. Unknown broker state, a non-Redis
  broker, or an offer older than the kind's `max_duration` keeps the send.
  Counter: `lodge_run_recovery_offers_pending_total`.
- Recovery publishes broker offers and counts state changes only after the
  scope transaction commits. A row or commit failure discards that scope's
  pending offers and action counts; other scopes continue independently.
  Rolled-back reservations remain eligible for the next sweep.
- An execution timeout of at least 90,600 seconds, covering the supported
  24-hour run budget, its outer actor guard, and startup/shutdown allowance. The release guard
  rejects a shorter timeout; the infrastructure template enforces the same
  minimum. This is a disaster ceiling, not an idle timer or a billed minimum.
  The bounded runner checks its delivery count and reuse window after each
  actor, and exits after 30 seconds if no ready work arrives. Persisted
  cancellation, lease loss, statement limits, and
  the stall detector still stop work that cannot progress.
- A delivery whose run claim is refused (a duplicate offer for a run that
  finished or that another delivery owns) does not count toward the execution's work budget:
  the runner acknowledges it and takes the next, up to 2,000 per execution
  (`worker_job.MAX_NOOP_DELIVERIES`, read from
  `backend.core.runtime.delivery_outcome`). Recovery re-offers each queued run
  whenever its two-minute dispatch reservation expires, so a multi-hour run on
  the single slot leaves every other queued run with a duplicate per expiry,
  and each would otherwise cost a container start.

Row and preparation checkpoints survive cache construction and every
nonterminal page commit. They are deleted only in the transaction that commits
terminal completion. Cache pages finish before the terminal event is created,
so interruption during cache work or final closeout can reuse all committed
rows without publishing a premature completion event. Worker recovery still
validates the source, mapping, and retained scratch before reusing that prefix.

## Fair turns across tenants

Every tenant's materializations share this queue and its few executions.
The broker delivers first in, first out, so without fair turns one project that
queued fifteen tables would hold every other tenant behind all fifteen.

The persisted run rows are the queue, and a delivery is only a wake-up
(`backend/modules/ontology/projection/fair_queue.py`). On each delivery the
claim first asks which run holds the next fair turn among runs that can be
delivered now: queued, claimable, not cancel-requested, with a live dispatch
reservation, and passing their own admission checks. Turns are dealt
round-robin across tenants, then across one tenant's projects, then
oldest-first inside a project. The tenant or project with the fewest live runs
goes first, then the one whose latest claim is oldest (one probe per project on
`ix_tabular_ontology_runs_project_last_claim`). Any run of the project holding
the turn may take it, and the project's existing concurrency and dependency
admission still decides whether it runs.

A delivered run that does not hold the turn is refused without consuming an
attempt or writing a `blocked_reason`. Its reservation is renewed in the same
transaction, and the actor sends a fresh offer to the back of the queue after
the refusal commits. A failed send is logged and left to normal recovery when
the reservation expires. The refusal is a no-op delivery for the Job, so
passing over a backlog costs milliseconds per message.

A worker never runs a run named by a different message. The message carries the
tenant, principal and branch scope the run executes under, and the tenant whose
capacity the metering middleware admits and charges.

A project holds the turn for at most 30 seconds (`FAIR_HOLD_GRACE`) as one
worker process sees it, unless one of its runs is claimed in that time. Its
offer can be live while its delivery is unreachable: metering delays an
over-capacity tenant's message by 60 seconds, and a rollout pause defers
offers. Without that bound every other delivery would refuse and re-offer in a
loop, and an over-capacity tenant would stall every other tenant. At most 25
conflicting candidates are checked ahead of a delivered run before it is
admitted.

A run whose mapping is no longer active never takes the slot. Superseding a
mapping (approving a newer version), retiring it, or deactivating it for an
unreadable source cancels its queued run in the same transaction, with an
error naming the mapping version and status. A running run finishes, and the
active version's cleanup reconciles predecessor outputs either way. The claim
repeats the check before the fair turn, so a mapping that became inactive any
other way (a branch merge promoting a supersede) has its delivered run
cancelled as a no-op delivery instead of executed. Inside a branch the status
change lands on a working copy with its own id, so Main's queued runs of that
mapping keep going until the branch merges.

Run recovery renews the reservation of every run whose message is still in
the broker. When recovery falls behind, reservations lapse while their
messages wait in Redis. A
delivered run whose own reservation has lapsed proves that, so the turn is then
judged over every queued run rather than only those with a live reservation.
Without this, the worker admitted deliveries in broker order, so a long
inline `storage_metering_30m` could stop recovery while one tenant took several
turns in a row. That task now runs on the
`maintenance` worker queue.

### The dispatch loop

Recovery is the run-lifecycle sweep, and it no longer runs as a scheduler tick
task. The scheduler process runs it every ten seconds on its own thread and its
own database connection (`backend/workers/run_dispatch_loop.py`), so no
periodic task can delay it and a deploy that waits on a task's drain lease does
not stop it. Before this, `asset_graph_sensors_2m` could rebuild a
network graph projection inside the tick; no materialization was offered
meanwhile, and a deploy waited on that task's lease. That task now runs on the `maintenance` worker
queue with a one-hour limit. Each pass sets a 60-second statement timeout and
commits on its own. A failed pass is logged and the next pass repeats it. Two
schedulers that overlap during a restart are safe: candidates are locked
`SKIP LOCKED` and every offer reserves its run first. The gauge
`lodge_run_dispatch_last_success_timestamp_seconds` records each completed
pass, and `LodgeRunDispatchStalled` fires when no pass has completed for five
minutes.

### Small runs do not wait behind large ones

With one regular slot per project, a load of a few rows can wait hours behind a
large one, far longer than it takes to run. Each project also keeps `LODGE_MATERIALIZATION_SMALL_RUN_LANES` (1) lanes that only a
run of at most `LODGE_MATERIALIZATION_SMALL_RUN_ROWS` (5,000) source rows may
take (`backend/modules/ontology/tabular_mapping/project_slots.py`):

- Live small runs fill the lanes first. Only small runs beyond the lanes, and
  every large run, count against the project's regular slots.
- A large run needs a free regular slot. A small run takes any free slot, but
  never a regular slot ahead of an older large run waiting for one, so a
  steady stream of small loads cannot hold a large one back forever.
- A run whose source table had no row count at enqueue (`rows_total` 0) is
  treated as large.
- A small run still waits for a live run of the same table, for a linked
  mapping, for a purge and for its tenant's share below.

When a run finishes, the worker offers the oldest waiter for the project's
slots and, separately, the oldest small run refused only for want of a slot,
so a freed lane is not left to a run that would be refused again. Setting
either value to 0 removes the lanes, leaving the regular slots alone.

Each queued run waiting for a slot also reports `estimated_wait_seconds`: the
project branch's live and queued runs replayed through the same slot rule,
timed from the project's own recent runs (the median small run as a floor,
and the large runs' rows per second), or its tenant's when the project has
none. Cache repairs are left out of that history. A run waiting for anything
else (a purge, a linked mapping, its own table, its tenant's share) gets no
estimate, and the replay counts no waits it cannot predict, so the UI shows
it as "starts in about".

### A tenant's share of the executions

Project admission runs one regular materialization per project at a time
(`LODGE_MATERIALIZATION_PROJECT_ADMISSION_CONCURRENCY=1` on the Job), plus
the small lane above. A tenant
with several projects could still fill every execution, so the Job also sets
`LODGE_MATERIALIZATION_TENANT_ADMISSION_CONCURRENCY=3`, one below the
execution ceiling. A claim counts the tenant's other live runs across all its
projects and branches under a tenant advisory lock taken before the project
lock. At the cap the run is refused with "this workspace's other
materializations are using its share of workers" as its `blocked_reason`, and
the run keeps its place in turn order. When a run finishes, the worker offers
the oldest run waiting for that project's slot and the oldest run waiting for
that tenant's share, so neither waits for its reservation to expire. Zero
disables the cap, which is the default outside the Job.

### Access-input contention backoff

A materialization waits up to ten seconds for its project's access-input fence
(`materialization.input_writes`). When an access re-check holds the fence
longer, the run refunds the attempt, returns to `queued` with "Waiting for
access input changes", and records a not-before time. Recovery and fair turns
skip the run until then. The wait doubles with each hand-back of the run,
from 10 seconds to a two-minute cap
(`backend/workers/materialization_input_retry.py`). Without it, recovery
offered the run again at once: a run could be dispatched
many times while one re-check held the fence. Once the fence frees,
the run starts within two minutes plus one dispatch-loop interval. Queue
positions still count backing-off runs, since they are still waiting.

### Offers the metering middleware delayed

The metering middleware delays an over-capacity tenant's message by 60
seconds on the broker's delay queue. Recovery treats a run whose offer is
still in the broker as already offered and only renews its reservation. A
delayed offer is moved to the ready queue only by a worker consuming the
delay queue, and the Job scales on ready work alone, so with no execution
running a delayed offer can stay put indefinitely. Recovery therefore ignores
a delayed offer whose due time is more than 60 seconds past
(`OVERDUE_DELAYED_GRACE` in `backend/core/runtime/pending_offers.py`) and
sends a fresh one. Before this, a project could have admissible runs
and no running materialization for minutes.

Run reads (`GET /projects/{project_id}/ontology/tabular/materialization-runs`,
`GET /ontology/tabular/materialization-runs/{run_id}`, the mapping run list,
materialize, cancel and repair responses) carry `queue_position` for queued
runs: how many queued runs of every tenant are ahead of it in turn order.
Executing runs are not counted, and the position names no other run.
Ontology Studio shows it as "Waiting for a worker: N jobs ahead" unless an
admission or rollout reason explains the wait.

Property-index and mapping-purge deliveries share this queue but are separate
run kinds. They keep broker order and do not take part in turn-taking.

## Deployment and cutover

The Job is declared in Bicep and uses the existing environment and worker
identity. The secure `runtime` parameter contains
`environment` and `secrets` arrays copied from the current materialization
worker. Never put resolved secret values in shell arguments, logs, or Git.
Job scaling rules use the Job schema, not the app's enclosing `custom` object.

Before allowing the Job to consume the production queue:

1. Verify the immutable backend image contains the one-shot runner and passed
   the normal release gates.
2. Provision against an isolated empty broker namespace, preserving the
   production resource limits. Override `LODGE_WORKER_BROKER_NAMESPACE` with
   that namespace and use the matching Redis key in the scaler; keep the queue
   name `tabular_materialization`. Both must be isolated before any execution
   starts. Test startup, identity, exit, and a template update during an active
   verification execution.
3. Acquire the existing owner-scoped admission pause. Verify no admitted
   materialization is executing before deactivating the old app revisions.
   Do not force-stop a busy worker on a timer.
4. Verify the old app has no active revisions or running replicas, then remove
   its definition from `worker.bicep` and its lane from the `deploy.sh`
   convergence loop. Deactivating revisions by hand is not durable: the next
   infra deploy recreates the app with an active revision, and convergence
   reactivates it, so both it and the Job bill the same queue. Rollback is the
   revert of that commit, not a dormant definition.
5. Set `LODGE_MATERIALIZATION_WORKERS_JOB` in the deployer's environment file
   to the Job name. The deploy loop then updates the Job and never converges
   the old materialization app. General and resolution lanes remain separate.
6. Switch the Job's broker namespace and scaler key to their original production
   values in one configuration update, release the admission pause, and verify
   the exact persisted run claimed by its first execution.

The deployer identity needs read/write access to the Job resource. Scope this
access to that resource. Release updates patch the future execution template;
they must not stop or delete existing executions. Existing executions keep
their original image and runtime context, so migrations must stay compatible
with those images.

Azure may acknowledge the template PATCH with an empty response body. The
release helper ignores that body and verifies the desired template and
successful provisioning through subsequent GET requests; acknowledgment alone
does not establish that the update succeeded.

For rollback, fence admission and first establish that no Job execution is
processing a delivery. Disable its event trigger before restoring an app
consumer. Never enable both consumers as a shortcut: they take from the same
queue, and both bill for it.
A failed template update does not authorize terminating active executions.

Restoring an app consumer means reverting the commit that retired it and
running `deploy.sh`, which acquires the admission pause and waits up to 30
minutes for the fleet to drain before it applies anything. Budget for that
during an incident; it is not a fast path. Rolling the Job's template back to
a previous image is the fast path, and is usually the one you want. The
retired app holds no unique state -- `worker.bicep` rebuilds its secrets from
`workerEnvironmentBase64`, which `deploy.sh` derives from `/opt/lodge/.env`.

## Relationship cleanup telemetry

Native relationship compilation preserves open-ended validity intervals: an
absent start or end is not an invalid observation. Malformed explicit bounds
fail the compilation, and a nonempty observation set cannot complete with zero
bundle rows. These failures occur before stale-output cleanup.

Time-series and aggregate mappings relate every source row to its entity, so a
snapshot feed lists one entity's relationship once per snapshot. When the
relationship type's registry cardinality is `many_to_one` or `one_to_one`, rows
of the same entity and valid interval compete and only the latest row's target
is written. Rows order like the `latest` time-series shadow: the mapping's
shared observation timestamp first, then source order, so a tie goes to the
later row. A row with a blank target or an unreadable interval does not
compete. Rows with different intervals each keep their own latest target.
Join-form relationships compete per entity, because their intervals live on
the join rows. Superseded edges and their evidence leave through the normal
stale-output cleanup of the run that superseded them. The ORM, compiled,
native and affected-identity passes share one selection
(`materialization/latest_relationship_rows.py`), and the recovery source graph
applies the same ranking. Multi-valued types and one-row-per-entity mappings
skip the selection entirely. The relationship identity contract is
`exact_contributions_snapshot_types_v4`, so outputs stamped by an earlier
contract are rebuilt by a full run instead of being reused or extended
incrementally.

After entity writes drain, entity-only selection and time-series shadow stores
release their scratch reservations before relationship compilation begins.
The raw relationship source and any shared native owner remain available.
Source-spooling failures also close the relationship store and release its
reservation; scratch admission limits are unchanged.

The native source endpoint dimension reads exact identity values from the
current run's prepared scratch when identity columns and row-filter keys do
not overlap. Reducing mappings do not reread permanent contributions or sort
already-deduplicated entity rows. Nonreducing mappings retain last-row-wins
selection. Run, generation, mapping, table, project, tenant, and branch scope
are checked before loading endpoints, with entity ownership checked as well.
Missing, malformed, or incompatible scratch identities discard the partial
dimension and restart through the scoped contribution lookup. Invalid legacy
identities fail rather than silently dropping endpoints. Streaming cursors
close on success and failure. Telemetry distinguishes scratch reads from
legacy fallback.

Run ownership locks use PostgreSQL `NO KEY UPDATE`: lease, cancellation, and
recovery mutations remain serialized while child-ledger foreign-key checks can
take `KEY SHARE`. Scratch reclamation still locks the candidate scratch rows
exclusively, but deleting an obsolete generation does not block the active
generation from inserting evidence against the same parent run. Terminal errors
are stored in full in the runtime's unbounded error columns.

`cleaning_relationship_evidence` reports candidate records examined, with an
unknown total. It is not a count of deleted records or a whole-run percentage.
Cleanup advances through mapping-owned source row keys, contribution IDs and
assertion IDs, and through scoped relationship contribution IDs; retained-only pages still advance and check
cancellation. Ownership and surviving evidence are checked before deleting any
assertion or relationship. A recovered execution safely starts the scan again.
Replacing a mapping removes predecessor evidence only from inactive versions
with the same table, entity type, and normalized row filter in the exact tenant
and branch. Active mappings and other row filters keep their contributions and
relationship evidence, including when several mappings share an entity.
A successor's later runs, forced rebuilds included, keep every predecessor
entity that carries a contribution from the successor mapping, whichever of
its runs wrote it (an unchanged entity keeps the stamp of the run that last
changed it); only entities none of the successor's rows claimed are archived.
A mapping's outputs can be purged only after it stops materializing.
Purge and materialization claims share a database admission lock: materializations
take it in shared mode and purges in exclusive mode. Their checks include live
`running` and `stalled` writers of the same tenant across projects and branches,
so a purge cannot overlap a materialization or another purge of its tenant.
A purge's writes stay in its own project and every statement it issues is
filtered to its tenant, so other tenants' writers do not wait for it, and it
does not wait for them. Expired leases do not hold admission. Existing
per-project materialization concurrency and dependency checks still apply.

A purge that a worker received and refused because a materialization of its
tenant is live makes that tenant's new materialization claims yield, with
"waiting: a mapping purge in this workspace goes first" as their
`blocked_reason`. The live runs finish, the last one offers the purge, and the
purge offers the oldest yielding run of each of the tenant's projects when it
ends, whatever its outcome. Before this, a purge waited for a moment with no
live materialization in any tenant and nothing made new claims wait for it, so a
purge could sit queued for as long as a project's materializations ran back to
back. A purge that was never delivered,
is being cancelled, or is past its deadline does not make anything yield.
`POST /api/ontology/tabular/mappings/{mapping_id}/retire` with
`{"confirm_mapping_name": "<exact mapping name>"}` retires an active mapping and
returns the mapping. A name that does not match exactly returns 409 and changes
nothing. Retiring keeps every entity, relationship, and evidence row the mapping
wrote, and records an `ontology.tabular.mapping.retired` domain event. Repeating
the request, or retiring a mapping that is already superseded or purged, returns
the current mapping unchanged. Inside a project branch, retiring a Main mapping
creates the branch's own copy; Main keeps materializing until the branch merges.
The route requires `tenant.ontology.manage` and access to the mapping's project,
the same authority as the purge routes. Outputs are then removed through
`POST /api/ontology/tabular/mappings/{mapping_id}/purge-runs`: first a preview
(`dry_run: true`), then a confirmed purge that names the reviewed preview. The
Ontology Studio agent's `retire_table_mapping` action follows the same path.

A purge run has a `scope`. `all` (the default) removes every output only this
mapping supports: it archives entities, and deletes their resolution decisions,
merge history and provenance. `links` removes only the relationships only this
mapping supports, with this mapping's relationship contributions, compact
assertions and row bundles. A relationship that another mapping or document
also supports keeps its row. It loses only this mapping's contribution, and its
source pointer moves to a surviving source. Entities, entity-level tabular
contributions, entity property provenance, resolution decisions, merge history,
time series, lineage and the mapping's status do not change. Use `links` when a
superseded mapping left duplicate links but still feeds records that other
mappings also feed. A confirmed purge must name a completed preview of the same
scope. A preview of either scope goes stale once any confirmed purge of the
mapping completes after it. The Ontology Studio agent passes the scope as
`purge_scope`, and the mapping's cleanup control offers "Preview link cleanup"
beside "Preview purge".

Mapping purge previews count physical relationship bundles even if their source
contributions are already gone. Purges remove those bundles in bounded pages and
fail if locked bundles remain. An already-purged mapping can be cleaned again
only when a fresh completed preview reports residual outputs; exact-name
confirmation, scope checks, and worker-side preview revalidation still apply.
The page's non-null evidence identities are checked with uncorrelated membership
predicates. PostgreSQL can hash each bounded page and discard its stale support
before fetching additional source rows; supporting evidence outside the page
continues to protect the relationship from deletion.

Aggregate relationship passes retain their prefetched source references for
one source batch, independently of persistence drains. A high-fanout row may
flush writes mid-batch without making subsequent rows reload their source
entity and contribution reference individually. The snapshot is discarded at
the next source batch; it does not grow with the full run.

When a relationship names a target DataTable, target selection considers only
active mappings with the requested entity type and identity columns before
choosing the latest version in the selected scope. Multiple entity types may
share one table; a newer mapping for another type is not a compatible target
or a self-reference. Explicit target mapping IDs must also match the requested
type and identity columns. This selection does not change unresolved-target
policy or remove source evidence.

Target lookups read the selected mapping and the superseded, retired or purged
versions of it on the same table with the same entity type, identity columns
and row filter. A new version reuses its predecessors' entities, so a mapping
that points at a table whose target mapping was just superseded keeps
resolving its edges before the new version materializes. The newest
contribution for a row wins. Sibling mappings on the same table stay excluded.

A source row that names a target the ontology does not have still
materializes; only that edge is missing. The run counts each such reference
once in `unresolved_target_count` and samples up to 100 of them in the
projection run's `deterministic_relationship_projection` stage details
(`unresolved_targets`, `unresolved_target_samples`). A replayed or resumed row
is not counted twice. The run status stays `completed`, because the row itself
did not fail. A target in another project is sampled once per relationship type
with a reason and no values (`target not resolved`, or `target project not
readable` when the mapping's approver or the person who started the run can no
longer read that project), so the report never reveals which of its records
exist, were deleted, or are restricted. Those targets match only records both
people may read now.

The relationship contribution scope index ends in `id`, matching the cleanup
keyset order after tenant, projector and write-scope equality. This avoids
scanning the global primary-key index to find each mapping's next page. The
online migration builds the replacement before dropping the old index; the
index count is unchanged after migration, although the new key uses more space.

Legacy tabular relationship cleanup walks each mapping using a partial
`(tenant_id, mapping_id, row_key, id)` index containing only contributions with
`relationship_id IS NOT NULL`. Migration 0545 installs this index before the
filtered reader deploys. Entity-only contributions are never scanned by this
lane; each page reads at most 2,000 legacy references. Tuple keysets preserve
duplicate row keys and remain valid when relationship deletion clears an
already-read contribution's reference. Branch visibility and affected-row
restrictions apply to every page, with cancellation checkpoints before the
first lookup and after each page. The `legacy_edges` timing reports actual
physical deletions plus inherited relationships hidden on the current branch,
and those removals contribute to the overall cleanup count.

The `stale_cleanup.delete_relationship_outputs` timing namespace contains
`scan_page` (inclusive), `select_page`, `branch_markers`, `delete_evidence`, and
`delete_edges`. Do not sum the inclusive page timer with its substages. Each
page publishes wall/CPU/database timing, call counts, and examined-item counts
before the checkpoint. The finalization checkpoint persists the shared timing
snapshot before committing each cleanup page; updating the in-memory timing
sink alone does not update the run row. Source measurements `cleanup_evidence_deleted` and
`cleanup_relationships_deleted` expose cumulative deletion counts for this
attempt. Repeated publication replaces the cumulative snapshot; completion
does not add those same page measurements a second time.

Run-backed predecessor cleanup uses these same bounded pages with no retained
keys for the superseded mapping. It does not route through the in-memory legacy
cleanup or issue individual assertion DELETE statements. Other mappings'
support still protects shared relationships, and examined counts continue
across predecessor mappings instead of resetting to zero for each mapping.

Deferred profile consolidation does not enumerate entity IDs or write profile-page
checkpoints. Finalization also skips the entity scan when the active, tenant-scoped
entity type has no declared initial state. Configured state machines retain bounded
pages, per-page definition checks, durable events and retry checkpoints. Skipped
phases report zero work rather than reusing the source-row total.
Semantic relationship lifting likewise avoids loading fact IDs when its rule set
is empty, including an empty rule iterator. Cleanup of removed current and
predecessor rule scopes still runs, so disabling a rule removes its stale outputs.

Streamed comparison timing includes client-observed fetch latency for existing
contribution lookups and unchanged identifier claims. SQL cursor-open events alone
do not include later server-cursor reads. These paths measure bounded result
partitions separately, including driver conversion and failed reads, while
excluding the consuming Python loop. `db_calls` remains the SQL execute count;
`db_seconds` includes those instrumented fetches. Other streaming paths require
their own fetch instrumentation; this metric is not server-only execution time.

Canonical-name property evidence identifies the source fields used by the chosen
name-rendering path. When a configured name is empty, the identity fallback cites
identity columns. Blank templates can fall through to a populated name column or
the identity; templates with literal text remain template-derived. Row and bulk
provenance writers apply the same selection, including Unicode whitespace in
template blank detection. Re-materializing repairs older configured-column
evidence through the existing provenance upsert without changing source values.

### Transient database recovery

A PostgreSQL statement timeout, lock timeout, deadlock or serialization failure
receives one automatic retry within the same materialization run. This is one
shared retry across all these causes; a different second cause does not grant
another retry. The worker first rolls back unfinished work, then queues
the run under its existing lease fence. Committed row and preparation
checkpoints and the running projection remain available to normal resume
verification. Checkpoints are reused only when that verification passes; a run
without a valid checkpoint starts from the beginning. The retry neither refunds the attempt nor extends the deadline.
The regular recovery sweep dispatches the queued run.

The active run error is cleared before the new attempt.
`execution_options.statement_timeout_retry` or `execution_options.lock_contention_retry`
retains the previous error, stage,
row count, attempt, time and complete prior phase snapshot after later progress
replaces the current status. Queuing clears the current phase counters and start
time; the next worker publishes new phase timing only when it starts that work.
The run inspector separates submission time from the first worker claim as
“Processing started”. A run awaiting its first worker claim has no processing
start; retries preserve the original processing start. The run list labels its
relative timestamp “Age” so queue time is not presented as work.
Completed entity and relationship counters include reused outputs; they do not
report how many database records were newly inserted.
A second transient database failure follows normal terminal failure. Permission
and integrity failures do not receive this retry. Operator database cancellation
is not a statement timeout, and persisted cancellation always wins.

Worker-recorded failures and operator cancellations close their owned running
projection audit record in the same transaction as the terminal transition. The
projection retains the complete backing error and records whether the materialization failed
or was cancelled. Completed stages remain completed; interrupted stages fail and
unstarted stages are skipped. Queued database retries keep the projection running.
Terminal closure does not scan graph outputs: unstamped output counts remain
unknown in the run list, while opening the detail computes exact current counts.
Failed terminal runs remain subject to scratch reclamation; never restore a
reclaimed cursor's fingerprint to force resume.


Queued pipeline advances hold one run-scoped execution lock on their governed
work connection. The connection remains pinned across transform progress commits;
a duplicate worker cannot execute or recover the same run concurrently. A lost
connection ends execution instead of continuing on a replacement without the lock.
After rollback, a new exclusive worker can resume a transform whose last committed
status was “executing”, within its existing retry budget. Its previous counters
remain in the retry evidence. Cancellation and ordinary source/snapshot admission
still run before work; side-effecting function and notification nodes are not replayed.
Release through the normal admitted-work drain so an older executor without the
connection fence has finished before interrupted-transform recovery activates.

Native profile consolidation stages the requested entity and existing-profile
fields before applying aggregate planner settings. Global entity/profile lookups
therefore retain normal indexed access while the high-fanout evidence aggregation
keeps its existing planner guard. Entity state is staged after alias overrides;
unchanged fingerprints still skip physical profile writes. The
`entity_profiles.stage_state` timing measures this bounded lookup separately.
A staged profile row version fences the final upsert against concurrent edits.
An indexed check after the upsert distinguishes unchanged rows from conflicts;
a conflicting page rolls back all its writes and restages its sources, up to
three attempts. Exhaustion fails explicitly with the page rolled back. These
savepoints preserve the caller's earlier work and do not lock parent entities
or overwrite a profile inserted or edited during consolidation.

Stale entity-type cleanup checks membership in the source table's active types
before reading the entity's unresolved-target metadata. SQL CASE preserves that
order even when PostgreSQL would otherwise push the JSON expression into the
source scan. Valid current-type entities therefore avoid fetching their full
stored JSON during this no-op check. Retired types still retain unresolved
placeholders and entities supported by documents or other tables; branch and
tenant scopes and the bounded archive/checkpoint flow are unchanged.

Prior entity cleanup reads visible entity IDs for the requested types before
probing their contributions for the current source table. It streams distinct
keys in bounded batches instead of enumerating keys belonging to unrelated
entity types. Eligibility follows the linked entity's actual type, project,
tenant, and branch visibility, including retired mapping contributions and
entities shared with another source. Current-generation entity and failed-key
scratch records continue to protect keys from cleanup.

SQL cursor-open wall time includes SQLAlchemy's initial server-cursor fetch.
Execute-event database timing ends before that fetch, while streamed-partition
timing covers later fetches. A cursor-open wall/database gap therefore must not
be interpreted as Python computation or fully attributed to a database query
without a driver-level measurement.

Property-provenance counters are applied to the materialization run only at the
batch's existing telemetry/commit boundary, after entity and relationship writes,
progress publication, and scratch flushing. Updating the ORM run earlier lets a
later provenance query autoflush it and hold a row lock against the independent
progress transaction. Deferring that mutation keeps progress and cancellation
responsive while committing or rolling back counters with their output batch.

### Graph relationship staging

Full and incremental graph builds read canonical relationship inputs once into
a temporary table, then index and analyze it before joining entity endpoints.
This gives PostgreSQL the expanded relationship count when planning the joins.
The snapshot contains topology, review state, freshness, and evidence class;
full properties, provenance, and observation dates remain in their source
records and canonical evidence readers. Branch overlays and bundled-observation
deduplication use the same rules as those readers.

Telemetry reports `prepare_relationship_inputs` separately from
`prepare_relationship_stage`. Both stages retain the normal statement deadline
and cancellation checks. The temporary snapshot is dropped on commit or rollback.

Edge insertion stages only missing connections, then writes at most 5,000 rows
per statement and reports the completed count between pages. The pages remain
in the same graph transaction: cancellation or failure rolls back the whole
refresh, leaving the previous graph intact. This bounds index-maintenance work
per statement without repeating the full relationship scan for every page.

### Logical evidence freshness probes

The graph cache signature fingerprints stored relationship inputs without
expanding bundle arrays or deduplicating logical edges. It includes physical
relationships, bundles, source-row contributions, mapping definitions,
projection records and relationship branch changes. Main and the selected
branch are included; mapping definitions are project-wide because bundles
reference mappings by ID across branches. Changes to currently hidden evidence
can conservatively invalidate the cache. Exact visible edge and observation
counts still come from graph construction and evidence readers.

Migration 0547 expands the existing contribution audit and branch-change indexes
with the fields these counters need. It builds each replacement concurrently
before dropping the old index, retains existing keys and audit coverage, and
does not retain an additional index after replacement. Index-only execution
also depends on PostgreSQL's visibility map; recently written pages may need
heap visibility checks until vacuum processes them.

Graph freshness counts retain complete legacy, compact and bundled evidence.
When suppressing a legacy row superseded by a bundle, the lookup uses the
existing branch-scope, mapping and source-row index keys before expanding the
bundle arrays. Canonical UUID validation preserves the previous nonmatching
behavior for malformed or uppercase projector mapping identifiers.

Migration 0540 replaces the evidence view with this equivalent indexed
predicate. Its two-second lock timeout prevents a long-running graph reader
from causing an unbounded migration wait. If the migration cannot acquire its
view lock, let the existing reader finish and retry the normal deployment.

The run inspector shows observed steps rather than inferring completed work
from a fixed phase order: record and relationship operations may repeat in each
batch. Queue admission reasons appear with the waiting status. Developer timing
details expose wall time, measured database time, database call count, current-thread CPU,
and item count separately; these measurements overlap and are not additive.
Relationship inserts, relationship evidence writes, and the first cleanup page
publish their operation before SQL begins, with operation-local counts. Unknown
cleanup totals remain unknown rather than reusing the source-row percentage.

Existing relationship evidence is checked before target preload, with each
operation published before its database work. The bundled evidence probe uses
the same source scope and array expansion as the canonical evidence view;
source projection reuse or a missing target entity does not hide retained
evidence. Empty bundles emit no evidence. The probe retains exact tenant,
project, branch, mapping, source-asset, source-row and source-entity checks.

A queued statement-timeout retry has no current-attempt error or failure kind.
Its exact prior error, phase counters and measured operation timings remain in
the retry audit snapshot. The inspector exposes that snapshot under Previous
attempt, with technical error text and recorded timings behind disclosure.
Missing historical measurements stay unknown; current-attempt timings are
never substituted for them. Retries retain the original attempt budget and
deadline, and a subsequent failure still appears as the current problem.

A completed run can certify that each matching source identity has one live
observation. Row mappings compare existing canonical row keys with the number
of observations processed; native latest/time-series preparation retains its
actual observation count before reduction. Filtered-out rows do not contribute
to that count. The certificate is tied to the source transaction, and durable
preparation counts are tied to their preparation generation. Older runs and
uncertified or grouped histories retain complete-history selection.

For a certified baseline, updates and deletions can select current inputs from
exact transaction changes. The selector reduces events by physical file/row
locator and requires the prior observation of every affected existing identity
to have been deleted. An append or activation that leaves an existing matching
observation alive uses complete-history selection. Identity changes retain both
old and new cleanup keys. The selected rows use the ordinary property,
relationship, time-series, provenance and fenced checkpoint paths. Ingestion
primary-key configuration is not used as a uniqueness proof.

`input_delta.selection_mode=direct_identities` records this source selection.
`decoded_snapshot_rows` and `downloaded_snapshot_bytes` describe the full-input
selection pass; eligible direct input avoids that pass. They do not describe
all storage traffic: `downloaded_bytes` includes change-reader traffic and
`schema_acquisition_bytes` separately identifies acquisition of the original
file for its exact Arrow footer schema. Current storage adapters download whole
objects for that schema read. The change reader releases its unused scratch
growth reservation once staging is complete; the retained immutable files
still consume physical disk space while the selected-input spool is admitted.

Repeated contribution IDs split a physical write batch before the duplicate.
This preserves ordered conditional-upsert behavior, including unchanged-tuple
and volatile-field semantics, without PostgreSQL's duplicate-conflict error or
discarding a source observation.

Failed current-generation checkpoints are retained for 24 hours, or until a
newer run of the same scoped mapping completes. Completed and cancelled runs
remain eligible for reclamation subject to dependent property-index ownership.
A successor may adopt a complete reducing-mode entity checkpoint only when its
source and semantic fingerprint match, its preparation and entity ledgers are
complete, its output bindings remain intact, and no intervening attempt may have
written outputs. Explicit full rebuilds, partial checkpoints, and reclaimed
checkpoints require replay. Copies commit
in bounded pages under the source run lock; the successor cursor is published
only after all copied ledgers are durable. Evidence retains its original producer
IDs rather than attributing earlier writes to the successor.

Cross-run prepared-input reuse pins the matching failed source run with a
shared row lock while verifying complete ordinal/payload coverage and copying
pages. The scratch reaper's existing nonblocking run lock skips that source
until the copy closes, including across destination checkpoints. Sources
already being reclaimed are skipped; incomplete sources are rejected before
any destination copy. Interrupted copy output is retired by changing its
preparation generation, then reclaimed by the normal reaper rather than
synchronously deleting payloads before rebuilding. Input checking, reuse and
retirement each publish their own progress stage.

Prior-record cleanup checks source keys in bounded, ordered pages from the table/tenant covering index. Each page subtracts the current run’s completed and protected keys before checking contribution project/branch scope and visible entity type. This avoids loading entity metadata for unchanged records and removes the single global sort that previously delayed the first cleanup result. The “Checking previous records” phase starts before the first query and advances for every checked key page, including pages with no stale outputs. Its count measures checked source keys, not deleted records.

### Relationship target identity types

Foreign identity values are converted to the target materialization snapshot's
actual Arrow column types before resolving existing entity keys. The latest
completed target run pins the immutable transaction; a newer queued run cannot
change the types of existing targets. Native Parquet tables read the authenticated
first-file footer with the same declared/physical schema merge as the source
reader, without decoding rows. Stale catalog TEXT declarations therefore do not
reject persisted numeric identities. Tables without transaction storage retain
their metadata-based lookup behavior. A nullable numeric foreign key
read as `101.0` therefore resolves the existing integer target identity `101`.
This applies to native compilation, bounded and paged direct lookups, and join
target hydration; it does not change persisted entity identity hashes.
When a branch inherits a target mapping from Main, it can use the snapshot
of the run that produced Main's records. A started run in the current branch
takes precedence. Sibling branches' run histories remain isolated.
A started target attempt on a different source snapshot must complete successfully
before dependent relationships use it. Partial or failed attempts produce an
explicit target-readiness error, rather than silently selecting older identity
types. An unstarted queued attempt does not change existing target types; retries
on the already completed snapshot retain those certified types. Self-targets
use the current source run and live join inputs match their active Arrow reader.

Conversions must be lossless: fractional or unsafe floating-point integers,
range overflow, boolean-to-number conversion, and decimal rounding do not
resolve a target. Text identifiers retain leading zeros and decimal identities
retain their declared precision and scale. Missing values keep the mapping's
existing null and unresolved-target policy. Native target-dimension telemetry
counts rejected conversions under `invalid_identity`. Typed Decimal values remain
numeric through prefetch and native Arrow dimensions. Join-ledger JSON restores
a decimal only when its pinned source column declares DECIMAL/NUMERIC and the
target is numeric; text sources are never parsed as numeric identities.

Output resume checkpoints include the target identity conversion contract. Deploying
a changed contract restarts output processing from row zero and retires the old
scratch generation. Independently certified prepared source rows and pre-hydration
join matches remain reusable; endpoint resolution and relationship bundles rebuild
under the current target identity rules.

Relationship mappings persist a server-owned `relationship_identity_contract` at
admission and execution. A missing or older contract cannot satisfy unchanged
run admission or certify a source-delta baseline, even if all source and target
versions match. Worker claim and synchronous execution replace supplied stamps
with the current implementation contract. Entity-only mappings retain their
existing reuse behavior. Same-source entity reuse ignores this relationship-only
stamp because relationships are rebuilt separately; prepared source ledgers remain
independent of the output contract.

Transaction delta schema acquisition reads the original Parquet header and footer
through bounded object-storage ranges. Arrow field types, nullability, field
metadata, and schema metadata come from the original footer; the existing declared
schema merge still determines the transaction reader's output schema. This avoids
downloading unchanged row pages solely to discover their schema.

For chunked AES storage, the reader authenticates the envelope terminal and final
record to establish the logical length, then authenticates each requested chunk
with its object key, header, position, and length. It retains at most two decrypted
chunks. Legacy encryption and noncanonical short-chunk envelopes use the existing
full authenticated download. Range reads validate the requested records; they do
not validate data pages that were not requested. Full-object reads retain their
existing complete authentication behavior.

For successful acquisitions, `input_delta.schema_acquisition_bytes` records physical bytes fetched for schema,
including encryption overhead and any range probes before a full-download fallback.
`input_delta.decoded_snapshot_rows` remains a separate row-decoding measure: zero
rows decoded does not imply zero schema transfer. Storage-operation admission and
accounting apply to the metadata lookup and each provider range. The range reader
does not change stored-size/quota semantics, source identity certification, or the
full-history fallback required for grouped identities.
Failed full downloads do not currently report partial transfer bytes.


Prior-output discovery scopes both contribution records and legacy entity metadata
to the source table's project and tenant, allowing the existing project index to
bound the lookup when the table has no earlier outputs.

Record-source cleanup reports its own phase before its first candidate query and
before each subsequent page. Queued-run progress counts deleted source records after the
page's fenced checkpoint; counts accumulate across predecessor mappings. The total
remains unknown, and the callback checks cancellation before starting another query.
Source rows already processed and the enclosing cleanup-step count are not used as
this operation's completion percentage.

Contribution reconciliation pages candidates by `(row_key, id)` inside one mapping and project at a time, using the existing covering row index. Retention checks are projected per bounded page, including pages containing only retained records; they do not filter an unbounded search for the next stale record. Every queued candidate page checks its execution fence, while progress counts only deleted records. The current scratch generation, protected contribution keys, affected row scope, tenant, project, and branch continue to govern deletion.

Native relationship compilation reports preparation, source matching, target matching,
source/value validation, relationship construction, consolidation, and observation
saving before each operation begins. Source cancellation probes retain that current
phase instead of reverting to the preceding time-series scan. Saving progress counts
folded relationship observations flushed to the batch writer; its total stays unknown
until measured. Completed source-row counts do not describe relationship completion.

After a successful materialization, identifier cleanup revokes source-defined
claims that were not observed in that run. Full runs examine the mapping's complete
source scope; incremental runs examine only affected source identities. The writer
records actual inserted and retained claim IDs in its existing SQL operation, and
unchanged-output and entity-reuse paths record the same evidence without refreshing
unchanged claims. This also retires an identifier removed or changed on a surviving
entity and repairs orphaned claims whose contribution was already deleted.

Cleanup reads bounded claim-ID pages through the existing scoped source index and
evaluates observation membership in PostgreSQL. It does not copy claim payloads to
Python or compute semantic hashes during cleanup. Tenant, project, branch, table,
entity type, mapping, and source-kind constraints preserve unrelated claims. Failed
rows suppress this cleanup; checkpoints between pages support cancellation and retry.
The output cursor contract includes the claim-ID observation version, so older
in-flight prefixes replay into a fresh scratch generation before cleanup. Prepared
source caches remain reusable independently of that output replay.

Scratch reclamation reads bounded pages in the existing run/generation index
order. It does not sort each generation by physical heap location before
selecting a page. Run and scratch locks, generation invalidation, active
property-index protection, and prepared-input reuse protection still govern
which rows can be reclaimed.

Incremental updates and deletions read old Parquet observations through authenticated byte ranges when supported. Only affected physical row groups are decoded, preserving their original file and row positions. Unsupported range transports and noncanonical encrypted envelopes fall back to the existing complete authenticated download at the same logical read offset. Transfer counters include range probes and fallback bytes; decoded-row counters include row-group batches, not just selected observations. Arbitrary historical identity reconstruction can still require a snapshot scan when no exact indexed source selection is available.

Grouped incremental runs use immutable physical-file identity indexes when every
active source file has complete coverage for the effective identity schema.
Coverage records every physical position before deletion vectors, row filters,
and pagination; invalid identities are counted but never become lookup keys.
A coverage certificate is independent of materialization success: the ordinary
completed baseline and exact transaction lineage remain mandatory. Snapshot
replacement, missing coverage, or insufficient capacity selects the existing
full reconciliation path explicitly.

The initial full source pass stages compact identity keys and physical positions
on bounded local disk, then publishes them in batches on the owning database
session. Subsequent runs index only previously uncovered files. Tombstones do
not rewrite old index rows: current transaction visibility and deletion vectors
exclude retired observations at selection time. Exact fully deleted files need
no index coverage and are skipped before lazy acquisition; the first file may
still be acquired to establish the effective source schema. Indexed selection preserves file
and physical-position order, applies the current row predicate after exact fetch,
and retains every surviving observation for affected identities. A required
Parquet row group may still decode more records than are selected.

Index headers belong to the run's branch. Branches reuse visible completed Main
coverage or build their own coverage once for inherited Main source files;
other branches' certificates are never visible. Source-file deletion cascades
its coverage and positions. Run-history deletion only clears the optional
builder-run audit reference. Namespace locks serialize publication without
blocking an overlapping run; incomplete coverage never authorizes a skip.

`LODGE_MATERIALIZATION_IDENTITY_INDEX_MAX_BYTES` limits estimated durable index
storage per table, identity schema, and branch (default 2 GiB). Admission charges
512 bytes per physical position, including invalid positions conservatively,
plus 4 KiB and the encoded identity configuration per file for header overhead.
A local PostgreSQL measurement with 100,000 positions and both required indexes
used 33,021,952 bytes (330.22 bytes per position); the admission estimate allows
55% overhead above that measurement. This is a conservative admission estimate,
not a promise about database bloat or WAL volume. Local staging separately
reserves at most 512 MiB and preserves 256 MiB of filesystem headroom.

The inspector displays `Indexing source records` with the current indexing count.
`input_delta.selection_mode=indexed_identities` distinguishes indexed reads from
snapshot scans; `decoded_index_rows` and `downloaded_index_bytes` account for
physical work separately from exact change rows and snapshot work. Missing
coverage records `identity_index_fallback=incomplete_file_coverage`, while source
metrics also identify capacity, visibility, or competing-publisher fallback.

Resumed workers seed their run-level progress counter from the durable count for
their exact current lease. New work then advances the progress timestamp without
waiting to exceed all work from previous attempts. Repeated stage counts and
stage-only heartbeats do not advance that clock. The initial read uses the same
dedicated progress pool as subsequent updates and retries on transient read failure.

Row-agent extraction pins the source transaction, row identity columns, and resolved
projection policy before reading. Row evidence carries that transaction ID. Its
projection proof records the source/configuration fingerprint and the owning asset
execution's ID, attempt, and start time; a reused queue row alone is not completion
evidence. Only an exactly matching completed projection can skip extraction, including
a completed extraction with no entities. Partial attempts must retry.

Resolver checkpoints bind to the full input rows and the model, prompt, and projection
configuration. Each checkpoint retains the preceding batches' contribution keys and
counts with its cursor. A failed batch causes a complete replay on retry and suppresses
stale-evidence deletion. Cancellation and superseded attempts stop between batches,
on model events, during cleanup, and at entity commit boundaries. Legacy row-agent
checkpoint storage supports Main and the standard projection stage order; unsupported
branches or custom stage permutations fail before model work.

Periodic scratch reclamation defers obsolete generations while a materialization
is running, stalled, or still holds an execution lease. Maintenance otherwise holds
the run row lock across its table cleanup and backlog queries, which can block a
healthy worker's commit fence. Unclaimed obsolete generations and terminal runs
remain eligible under the existing row locks, preserving claim/recovery ordering.
Deferred scratch consumes disk until ownership ends; existing capacity limits and
fallbacks remain in force. The worker's lease fence and lock timeout are unchanged.
The scheduled cleanup tick also waits while a property-index child is running or
stalled, including legacy status aliases. This avoids scratch scans competing with
index writes after the parent has completed. Cleanup resumes after active indexing
ends; its deletion eligibility and recovery locks are unchanged.

## Pipeline ontology completion

Completed tabular runs publish the same final row, entity, relationship, and failed-row
counts in their asset materialization receipt and `ontology.tabular.materialized`
event. These counts include reused outputs. The inspector separates **Processed in
this run** from **Last written by this run**: projection ownership counters retain
the original producing run and can therefore be smaller, including zero, after an
unchanged refresh. Do not replace ownership stamps with reconciled totals when
checking closeout receipts or repairing lineage.

A DataTable node in `ontology` or `ontology_projection` mode must remain running
until its approved mapping workers report successful completion. Recording the
table's materialization event or finishing an asset-queue dispatch is insufficient:
the tabular asset dispatch only enqueues the dedicated materialization worker.
Ordinary reference and upstream-table modes retain their table-output semantics.

Pipeline completion evidence records the exact table transaction, mapping version,
configuration fingerprint, schema, policy inputs, relationship dependencies, and
immutable materialization run IDs. An older active run may delay admission but
cannot satisfy a different request. A changed source or mapping fails the frozen
request with an instruction to start a new pipeline run. Repeated scheduler
advances reuse the saved child references; required border mappings also keep the
pipeline nonterminal until their children finish. Failed, partial, and cancelled
child outcomes do not count as successful ontology output.

Cancellation uses persisted pipeline ownership and the normal worker cancellation
request. A pipeline does not cancel another producer's reused child, and an owned
child with another active pipeline waiter continues for that waiter. Child workers
retain their own cooperative cancellation and lease fences.

Producer attribution remains in the run's full execution options and pipeline
completion evidence. For `managed_pipeline` producers only, `producer_id`,
`managed_pipeline_run_id`, `managed_pipeline_run_node_id`, and `trigger_actor_id`
do not change the semantic baseline. The context's
`pipeline_ontology_mapping_fingerprint` (which hashes the mapping's `updated_at`)
is not compared for output reuse either; the run's mapping content fingerprint
proves the mapping instead. Different pipeline invocations can therefore
reuse unchanged completed output and certify append/update/delete baselines.
Node identity, policy inputs and unrecognized context values remain semantic;
this rule does not discard arbitrary producer metadata. The trigger kind is
not semantic for reuse (see Incremental materialization and verification).

Row-agent table outputs use their latest immutable projection proof, including
source transaction and identity columns, compiled contract, and exact policy
fingerprint. Queue success cannot replace this proof. Empty completed output is
valid; blocked, failed, or partially completed output is not. Row-agent extraction
retains its existing Main-only and standard-stage-order restrictions.

Each pipeline-owned row-agent enqueue records a unique generation token in the
existing queue source field and its pipeline receipt. Cancellation checks that
token under the canonical queue lock, including when the scheduler has not yet
observed the first worker attempt. Shared pipeline waiters and later external
trigger requests preserve the work. Mapping children are offered to the broker
only after their enclosing pipeline transaction commits; durable recovery can
re-offer a committed child if that broker offer fails.

### Repairing retained entity lineage

Entity source contributions retain their original producing run when unchanged
outputs are reused. Lineage reconciliation uses the current run's observed
contribution IDs, including reused contributions, rather than selecting only
contributions whose producing run is the current attempt. Row lineage is one
`asset_edges` row per (table, entity, row locator) and one
`asset_edge_snapshots` pin per source snapshot that observed the row. The pin
carries the source transaction and the original producing run's attribution;
the edge locator carries the row alone, so re-ingesting an unchanged table adds
pins, not edges. Delta runs check only their observed outputs; existing edges
and pins are not updated. When the source transaction is known, a row edge
without that transaction's pin does not certify the snapshot. Repair adds the
missing pin to the existing edge and leaves the edge unchanged.

For an already completed mapping, preview one bounded repair page with:

```bash
python -m backend.scripts.repairs.repair_tabular_entity_lineage \
  --tenant-id TENANT_UUID --project-id PROJECT_UUID --run-id COMPLETED_RUN_UUID
```

Use the latest completed run for the mapping. The command refuses a superseded
run. Add `--apply` to insert missing edges and pins from that page. Save each JSON receipt,
then pass its `next_cursor.after_row_key` and `next_cursor.after_id` using
`--after-row-key` and `--after-id`. Continue until `next_cursor` is null.
The default page contains at most 1,000 contributions; `--batch-size` accepts
1–5,000. Each invocation commits one page, so interruption preserves completed
pages and rerunning a page is idempotent. Preview is read-only. This procedure
repairs lineage from existing evidence; it does not rerun extraction or modify
entity values.

### Folding snapshot-pinned row lineage

Row edges written before snapshot pins carried the transaction in their
locator, one edge per row per snapshot. Fold them into one edge plus pins as the
schema owner. The report is read-only. `--apply` folds, committing each batch
(every edge between one table and up to `--entities-per-batch` entities), so an
interrupted run resumes from the edges still pinned:

```bash
python -m backend.scripts.repairs.compact_tabular_lineage_snapshots
python -m backend.scripts.repairs.compact_tabular_lineage_snapshots --apply
```

For each row it keeps an existing unpinned edge, or else the oldest pinned edge
with the pin removed from its locator. Every folded edge becomes a pin with its
own metadata, emitter, actor and time. Pins a folded edge already held move
with it. Unit provenance and corrections move to the kept edge before the
folded edges are deleted. `--tenant-id` and `--datatable-id` narrow a run.

### Correcting a stale closeout receipt

A completed tabular run can have a legacy receipt whose counters were captured
before the final counters were published. Use the operator procedure below to
preview a correction against the exact original receipt and completion event:

```bash
python -m backend.scripts.repairs.repair_tabular_closeout_receipt \
  --run-id RUN_UUID --receipt-id ORIGINAL_RECEIPT_UUID --event-id COMPLETION_EVENT_UUID \
  --tenant-id TENANT_UUID --project-id PROJECT_UUID \
  --reason 'Reconcile receipt counters with completed run and completion event'
```

Use `--legacy-null-tenant` instead of `--tenant-id` only for a null-tenant scope.
Add `--apply` to append the correction. The procedure requires the latest completed
run, unchanged source transaction and mapping version, matching branch and tenant,
and agreement between the run's final counters and the original completion event.
It validates the linked projection but preserves its producer-owned output counts.

The original receipt and event remain intact. A new canonical receipt identifies
its original receipt, evidence event, audit event, reason, and previous counters.
Only `ontology.tabular.materialization_receipt.corrected` is emitted; completion
is not republished and descendants are not retriggered. Repeating the same repair
returns the existing correction after validating its audit linkage. The apply
transaction shares materialization admission's mapping lock, and any error rolls
back both correction and audit event. Statement and lock waits are bounded.


## Complete graph artifact reads

The network view stops automatic projection polling after a terminal execution
failure. **Recompute graph projection** remains available when the server allows
recomputation, even if no usable artifact exists. Retrying resumes status reads;
the control is disabled while the request is pending or the execution is queued
or running. A rejected retry leaves the failure visible and can be retried.

A committed relational projection can be reused after a binary artifact failure;
projection completion alone does not mean its downloadable artifact is ready.
The full artifact reader builds transaction-local visible-node ranks and selected
edges, indexes their identifiers, and analyzes them before reading relationship
bounds. Node arrays and edge indices use the same post-policy ordering. Exact
relationship IDs select every contributing observation, including legacy IDs;
branch precedence and unbounded time intervals retain the canonical reader rules.
The bounds reader aggregates only relationship identifiers, branch visibility,
and observation times. It does not select or sort representative relationship
metadata. Visible bundled observations supersede physical bounds after branch
overrides apply; any missing bound keeps that side of the interval unbounded.
Temporary inputs are removed on success or rolled back with the read savepoint
on failure. This path creates no persistent indexes and retains the existing
statement and execution deadlines.

Execution telemetry reports node/edge preparation, indexing, statistics, reads,
community counting, and cleanup separately. SQL cursor creation, initial row
prefetch, subsequent fetches, and failed waits are accounted separately from
Python packing. A failed stage retains its last processed/total counts. The
post-commit maintenance duration measures only table maintenance, excluding
artifact generation and commits. These phases are also exported by the network
projection metrics collector.

## Automatic table maintenance

PostgreSQL autovacuum maintains identifier claims, search terms, time-series
source/property references, cached values, observations, and entity embeddings
independently of materialization jobs. Migrations `0553` and `0554` give these
tables a vacuum trigger of 1,000 dead rows plus 2% of estimated rows, an analyze
trigger of 1,000 changes plus 1%, and an insert-vacuum trigger of 1,000 inserts plus 5% of estimated
unfrozen rows. The server's normal worker concurrency and I/O budget still apply.
Existing maintenance settings for entity contributions and property provenance
remain in effect. No manual vacuum or scheduled agent run is needed to trigger
routine maintenance, and materialization completion does not wait for it.

The minute scratch reaper also returns physical storage after interrupted
materializations. Once no materialization or property-index run is active, it
drains terminal scratch in bounded pages. If all six transient scratch tables
are then empty and their combined heap, index, and TOAST footprint is at least
256 MiB, it makes a 250 ms bounded exclusive-lock attempt, rechecks emptiness under
that lock, and truncates the tables together. Busy or nonempty tables are left
untouched for a later tick. This closes the gap where deleted scratch was
reusable inside PostgreSQL but continued to consume provisioned storage.

Keep `autovacuum` and `track_counts` enabled at the server. Thresholds make a
table eligible for maintenance; they are not completion deadlines. Diagnose
continued backlog with `pg_stat_user_tables` (dead rows and last autovacuum),
`pg_stat_progress_vacuum` (active work), and long transactions in
`pg_stat_activity` that can retain old row versions. More frequent vacuuming
does not eliminate expensive writes or guarantee a rebuild duration.

## Bounded representative-row gather

Native latest and time-series preparation selects physical source ordinals using
only identity and recency columns. Its full-column pass filters Arrow batches to
those ordinals before DuckDB joins and orders the representative output. Ordinals
remain positions in the original source sequence; duplicate requests preserve
output multiplicity without duplicating the input membership. The pass reads to
completion, including empty selected batches, so later source failures and
cancellation checks remain visible.

The ordinal cursor fetches 5,000 positions at a time. Full source rows remain in
bounded Arrow batches rather than an identity-sized Python collection. Source
files are still decoded once for this full-column pass; this optimization reduces
DuckDB input, sorting, and scratch work, not necessarily Parquet bytes read.
Existing memory, scratch, lease, and source-pin checks remain in force.

Graph rebuilds renew their execution budget only when a new stage begins, a row count advances, or more bytes are written. The dispatcher uses that recorded progress when checking for a stale graph execution. Repeated heartbeats alone do not keep a run alive. Explicit caller deadlines, per-statement timeouts, operator cancellation, and atomic rollback remain in force.

The admin execution queue includes running jobs as well as queued, cancelled,
and failed jobs. Its summary uses the same status filter, and running rows expose
the existing cooperative Cancel action. Running and cancelled rows show their
actual state rather than promising a retry.

Network layout keeps link endpoints in the binary request's packed arrays rather
than allocating one JavaScript object and three physics arrays per link. The
two-dimensional link kernel preserves the pinned d3-force-3d defaults, link order,
duplicate weights, and deterministic random sequence. Node runs with a 768 MiB
old-space limit to leave room for the Python parent and other worker processes.
This is not a total RSS or container-memory limit.

A local Node 22 arm64 comparison with 847,302 nodes, 2,541,906 links, and 20
refinement ticks produced identical binary coordinates. Peak Node RSS fell from
2,089,056 KiB to 861,952 KiB; elapsed time was 61.0 versus 57.8 seconds. These are
synthetic single-process measurements, not production throughput guarantees.
Monitor aggregate worker memory during deployment verification; exhausted Node
memory remains a visible layout failure, never permission to omit graph data or
substitute a physics-free layout.
