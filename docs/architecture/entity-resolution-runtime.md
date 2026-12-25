# Entity resolution runtime durability

## Matching records across projects

A run on a project branch compares that branch's records with the target project's Main.
The run reports the number of readable records on each side. If the target count is zero,
check that the directory has been published to the target project.

Required matching fields and confidence thresholds apply across projects. A conflict
can rule out a match. Missing required evidence sends the pair to review. Reviewers
see each member's current fields according to their access in its own project.


The deployment VM receives the `Lodge Worker Job Release` role only on the
resolution Job. It can read the Job, preserve its secrets, and update future
execution templates; the role grants no execution start, stop, or delete
actions. Worker deployment creates this assignment after creating the Job,
using the VM identity returned by the infrastructure foundation.

Identity resolution remains an API/worker workflow. The admin API creates one
queued root run, the entity-resolution worker claims it, and the fixpoint
controller applies complete graph passes atomically. M3 is a scoring service;
it does not own candidate generation, decisions, graph revisions, or cycle
termination.

After activation, the deferred entity rewrite pins one database connection so
its temporary staging tables survive batch commits. It commits the caller's
lookup transaction before taking that connection, leaving the second pool
slot available for progress, cancellation checks, and run lease heartbeats.
Interrupted rewrites resume from the active revision's pending sync marker.

The dedicated resolution worker has three main SQL connections and no
overflow. During scoring, one belongs to the pass transaction, one protects
the checkpoint's first-valid-writer advisory lock, and the third admits and
accounts for object-storage operations. Checkpoint writes run serially in the
scoring coordinator even when model requests run concurrently. The coordinator
collects unreachable response objects every 25 completed packets and after the
scoring pool exits. Closed HTTP responses can retain cycles containing response
bodies and TLS state; a long-lived entity heap postpones automatic full-generation
collection. Periodic collection leaves referenced decisions and checkpoints intact.
Storage admission must commit independently; sharing the checkpoint transaction would
release its lock before the artifact and manifest are reconciled, so it commits on
the worker's control pool. Including heartbeat, progress, control, and vector pools,
the replica remains within its existing ten-connection budget at eight connections
maximum.

While an external adjudicator is working, the pass transaction temporarily
disables PostgreSQL's idle-in-transaction timeout with `SET LOCAL`. A model
batch can exceed the database's idle limit even though progress and lease
heartbeats continue through their separate connections. The previous timeout
is restored before classification resumes; commit or rollback also clears the
override. This does not commit partial candidates, change pool or server
defaults, or bypass worker deadlines, cancellation, or lease ownership.

The ontology console's "Last built network" totals come from the completed
network projection, using the network workspace's world-type scope. They
include bundled relationships and canonical endpoints after resolution.
During a rebuild the console retains the previous completed totals; before
the first build the API returns null counts and the UI says the network has
not been built. Polling does not expand bundled observations or count physical
relationship rows, which would omit mappings stored only as bundles.

PostgreSQL vector retrieval materializes the selected canonical source frontier
before running per-source neighbor searches. Each source vector is copied through
the float32 array representation once; its values and dimensions remain unchanged.
This prevents repeated retrieval of out-of-line vector storage and keeps later
passes from searching unrelated sources before applying the frontier filter.
Neighbor distance, scope, reservoir limits, and saturation checks still apply.

## Configured M3 inference

Configured resolution models are project Model Assets with an approved version,
active release, ready Model Workspace deployment, and approved model card. The
contract pins all four identities and the served model/render specification.
Lodge AI Enterprise entitlement is required both when listing and using them.
Retired versions, unavailable deployments, incompatible runtimes, and missing
pins stop the run instead of switching to an environment endpoint or another
adjudicator.

Each configured M3 batch goes through Model Workspace inference admission and
`/predict`, with persisted inference identity, cost accounting, quotas, tenant
and project policy, and request replay. Batching preserves tenant, branch, and
principal context in scoring threads. Payload limits split batches; policy or
budget denials hold the run. Retries inside one dispatch reuse its request key;
a new dispatch receives a distinct admission identity.

A batch the model app could not answer because no replica was serving
(`model_app_unavailable`: Azure 502/503/504 or a request timeout, typically a
scale-to-zero cold start) waits for the app's `/health` to report ready, for up
to 20 minutes shared by the run's batch threads, while the run's progress shows
"Starting M3" and cancellation is still checked. The batch then runs again under
`<key>:attempt-<n>`, because admission never re-runs a key that already started;
the failed request stays on record. At most three attempts per batch.

Scoring threads run as the delegator and draw from that principal's SQL pool
(`LODGE_WORKER_DATABASE_POOL_SIZE`, overflow `LODGE_WORKER_DATABASE_MAX_OVERFLOW`).
Each batch holds one connection at a time for its work (admission, execution,
or failure recording), and while that session is open its serving check
briefly opens a second, fresh reader that checks the delegator's signed
serving intent. The run therefore keeps
`min(policy concurrency, spare pool connections / LODGE_WORKER_THREADS - 1)`
batches in flight, never fewer than one, leaving one connection per actor
thread free so waiting readers pass through it in turn. In the resolution Job
that is two. Three batches in flight on the Job's pool of three left none free:
each held its work session waiting for its reader, which is how the pool
exhausted when the model replica restarted mid-batch and every batch failed at
once.

A batch that still finds no free connection while it is being admitted gives
back what it holds and tries again within the same wait budget as a refused
admission. Nothing was sent to the model yet, so the retry uses the same key.

The model app's health probes wait 10 seconds for `/health`, and Azure restarts
a replica only after six missed liveness probes 30 seconds apart. With Azure's
one-second default, a T4 replica scoring a 256-pair batch missed three probes
and was restarted mid-batch, which failed the batch with no output and began
another cold start.

Each configured M3 request is packed to a budget of pair text,
`governed_scoring.configured_batch_bytes`: 180 seconds (the Azure Container
Apps ingress ends a request at 240 seconds, less a margin) times the T4
profile's measured 1 KB of pair text per second, divided by the deployment
policy's concurrency. The model server runs one request at a time and the
policy admits up to its concurrency at once across every run, so the last
admitted request waits out all the others. At a concurrency of 8 that is
22.5 KB per request. A pair larger than the budget goes alone.

A request past the ingress cap gets a 504 `stream timeout`, the same answer the
ingress gives while a replica is still starting, so the cold-start gate resends
the batch. Time grows with the bytes of pair text, not the number of pairs, so a
few pairs carrying long evidence can pass the cap when many short ones do not.

Render-v7 identity evidence is preserved as the complete optional third pair
field. The managed runtime advertises `governed_pair_schema: identity_evidence_v1`
in inference telemetry and authenticated metadata. Model calibration is loaded from the approved version's hash-verified manifest and metadata artifact, avoiding a separate GPU wake-up request. A configured deployment without that capability
must be updated before it can score; older `/predict` implementations must not
silently drop identity evidence.

Runtime placement remains subject to the tenant's allowed regions, profiles,
monthly budget, and per-request cost ceiling. Registering a model does not
authorize another region or increase any spending limit.

## Resolution job lifecycle

Production resolution uses one event-driven `lodge-resolution-jobs` execution
per broker delivery. It retains the normal scoped actor, cancellation, renewable
run lease, metering, and durable checkpoints. One execution runs at a time with
1 CPU, 2 GiB, and one actor thread. A queue becoming empty after dequeue does not
end the execution. The runner exits after acknowledgment, on failure, or after
30 seconds without a delivery. Azure's 90,600-second execution ceiling covers
the actor's 24-hour limit plus startup and shutdown; it is not an idle timer.

Use `materialization-job.bicep` with `lane=resolution`, the existing resolution
identity and secure runtime configuration. Validate a new Job against an isolated
broker namespace and matching scaler key before enabling the production queue.
Pause the old app's admission and wait for its active message to finish before
retiring its revisions. Never force a cutover while a run holds a live lease.
The old resolution app is absent from the infrastructure template and convergence
loop, so a later infrastructure deployment cannot recreate its consumers.

Set `LODGE_RESOLUTION_WORKERS_JOB=lodge-resolution-jobs` in the deployer's private
environment after cutover. Releases patch future execution templates with
`containerapp_job_release.py --lane resolution`; they do not stop active
executions or reactivate the retired app during rollback. The Job uses its own
`lodge-resolution-job` admission fence, independent of app fleet rollouts.

Repair, restore, and batch-adjudication jobs commit their result metadata with
the graph revision and final counts. If a delivery subsequently fails, the
normal retry API requeues the same job. The worker verifies that its completed
result points to an activated operator-repair revision in the same tenant,
project, and branch, with the original requested decisions. It then finalizes
the existing result without replaying verdicts or reactivating an older graph.
Missing or conflicting revision evidence fails closed. A retry does not treat
accepted decisions as proof that every proposed merge passed cannot-link rules.

Batch-adjudication results distinguish accepted verdicts from retained graph
merges. `retained_decisions` excludes accepted edges blocked by cannot-link
constraints; `decisions_blocked` counts those edges, and the adjudication
receipt lists their `blocked_decision_ids`. A completed job with blocked edges
does not establish complete resolution. Review the conflicting evidence before
changing a cannot-link decision.

Successful repair completion clears the run's previous error and publishes the
normal terminal-state domain event in the completion transaction. Duplicate
deliveries of an already completed run remain no-ops.

## Automatic runs after source refreshes

A tabular materialization (spreadsheet tab, connector sync, scheduled refresh)
that creates or changes entities requests a resolution run for the mapping's
entity type, on the project branch it wrote to
(`identity_resolution/runs/automatic_runs.py`; promotion in
`automatic_run_promotion.py`). A request needs all of:

- at least one new or changed entity (the same count that schedules property
  indexing; an unchanged refresh requests nothing);
- a world-stratum type, or an operational type whose own `deterministic_only`
  contract has a composite key that matches across sources. Operational types
  are never compared by similarity, a key confined to one source only repeats
  that source's own identity, and a wildcard contract says nothing about one
  type, so none of those start a run;
- an active contract whose strategy is `deterministic_only` or
  `probabilistic_auto` (`disabled` and `qa_sample` never run automatically),
  and that passes the same validation as an API-started run. The type's own
  contract governs; without one, the project's wildcard (`*`) contract does,
  and the request is then a `*` run. A type whose own contract disables
  resolution is never swept in by the wildcard.

Contracts with a `related_entity` key have a second trigger, because what such
a key matches changes when links change or when the linked records are merged,
without any entity of the type changing
(`identity_resolution/runs/linked_record_requests.py`). When the materialization
worker finishes a refresh of the project, and when a resolution run ends, the
groups those keys would merge are read from the graph, and groups waiting to be
merged request a run with trigger `linked_records`. A link changed any other
way, such as by hand, is found the next time either happens. The request stores
a digest of the whole set of groups. An unchanged set requests nothing more once
a run answered for it, so a pair the run declined to merge is not retried until
the set changes. A run that failed is asked for again, up to three in a row.

Requests and runs are keyed by the governing contract's type, so "per type"
below means per contract type.

The request is a `pending` run row written in the materialization's own
transaction, so it commits with the entities it covers. A run reads its
candidate set after it starts and never re-reads it, which decides how requests
coalesce per (project, branch, type):

- An unstarted `queued` run still covers the new entities. The request takes a
  `FOR SHARE` lock on it, so the worker's queued-to-running flip waits for the
  materialization to commit, and records the run as coalesced.
- A started run (`running`, `cancelling`, or `queued` again after a worker
  handoff) may already have read its candidates. The request joins the type's
  one `pending` follow-up, or creates it. Several tabs refreshing at once leave
  at most one active run plus one pending run per type; requests that race on
  an empty slot are collapsed into the oldest when promoted, and the rest are
  cancelled with `coalesced_into_run_id`.

A pending run sits outside the one-active-root index, so a request never waits
on another materialization's transaction. Promotion turns it into a `queued`
run once no run of the type is active, re-reading the contract first: a
contract that stopped being runnable cancels the request, and one that fails
validation fails it with the reason. Promotion runs right after the
materialization's terminal commit, after a resolution worker finishes any run
of the type, and on every `entity_resolution_recovery_1m` tick for requests
stranded by a crash or a synchronous materialization. Resolution then executes
on the resolution Job; the materialization Job only writes the row.

Automatic runs set `apply_auto_merge=true` and run to convergence. The
contract decides what merges: `auto_apply_confidence`, the auto-merge
confidence floor and `application_policy` define the auto-merge band,
and activation gates withhold every merge of a run that fails them. Pairs the
Fellegi-Sunter stage cannot decide always go to the adjudicator: M3 when it is
served, otherwise the LLM judge, under any `review_mode`. People receive them
only when neither adjudicator exists. `review_mode` governs only M3's own
below-threshold tail: `llm` sends it to the LLM judge for a second opinion,
`manual` lets M3's verdict stand under the contract thresholds (a
below-threshold `same_entity` goes to review).
`apply_auto_merge=false` would turn the whole auto-merge band into proposals,
which the contract cannot express; it stays a per-run choice on
`POST /api/admin/entity-resolution-runs`, whose default remains `false`.

The materialization's projection run records the decision in its
`entity_resolution` stage: `completed` with `outcome` `enqueued` (the new
request's `resolution_run_id`, plus `starts_after_run_id` when it waits) or
`coalesced` (the run it joined), or `skipped` with `reason` `operational type`,
`no active contract` (with `contract_strategy`), `no new or changed entities`,
or `contract cannot run` (with the validation message). The request's
`metadata_json.requested.trigger` names the materialization run and mapping.

Pending runs appear in the run list and the Resolution monitor ("Waiting for
the current run") and count as active work for branch merge checks. Cancel a
pending run with the normal cancel endpoint; it becomes `cancelled` at once.
Cancelling the running run does not cancel its pending follow-up.

### Runs after a policy change

A changed policy is applied without waiting for new data. Every
`entity_resolution_recovery_1m` tick, before it promotes pending runs, checks
each enabled automatic contract in each branch scope against the type's latest
root run, in any status, and requests a run when nothing of the type is active
or pending and either:

- the latest run executed an older contract version and the type has a live
  entity, or
- the contract is `probabilistic_auto`, the latest run recorded an older
  `binary_fs_scorer_revision` (or none, from before runs recorded it), and live
  stale FS rejections remain.

The request goes through the same coalescing path as a materialization's, with
`metadata_json.requested.trigger` `{"kind": "policy_change", "changes": [...],
"previous_run_id": ...}`, where `changes` lists `contract_changed` and/or
`fs_revision_changed`. A run records its contract and FS revision when it is
created, so each change requests at most one run, and a run that fails under
the new policy is not retried by the tick. A request whose contract fails
validation is recorded as a failed run with the validation message, for the
same reason. A type with no earlier root run is never started this way: its
first run still comes from its first refresh.

## Auto-merge safety

Extracted entity types are adjudication evidence, while the project's rigid
world-type DAG defines which records may safely share identity. Wildcard runs
therefore score across world types, but a `same_entity` outcome auto-applies
only when both endpoint types belong to the same rigid family. Unknown legacy
types remain same-type-only, non-world types never resolve, and person-like
endpoints use the configured person auto-merge policy even under a wildcard
contract.

A `conflicting_property` rule may set `required: true` to require a known,
consistent value on every original member of an automatic merge component.
`value_aliases` maps equivalent source labels to canonical values; canonical
values are accepted directly, and labels absent from that vocabulary are
unknown. Conflicting known values produce `cannot_link`; missing, unknown, or
internally inconsistent required facts hold the candidate for review. This
validation runs before accepting decisions, including after learned scoring.

Contracts with an enabled `binary_fs_scorer` and an acknowledged binary entity
type reject known hard-identifier and configured-property conflicts before
statistical, M3, or LLM scoring. The usual cannot-link evidence is retained with
`rejected_before_scoring: true` and a `sql_deterministic` backend. Equivalent
aliases and missing or unknown values do not create a hard conflict. General
categorical contracts still adjudicate conflicting pairs because a directional
specialization may be valid even when merging is forbidden.

Run summaries record `candidate_pairs_rejected_before_scoring` separately from
`candidate_pairs_adjudication_requested`; partition checkpoints preserve both.
A pass that rejects every pair on hard constraints needs no model backend, but
activation, completeness, and review gates still apply. Releases update future
worker executions without interrupting an execution already holding a live lease.

Deterministic records that share one hard identifier use PostgreSQL candidate
storage and bounded decision batches, including groups with more than two
source records. Every member must belong to one identifier group with one
keeper. Overlapping identifier groups retain full component validation.
Protected decisions are checked between every member, and relationships
between non-keeper members hold the group's new merges for review.

## Branch-scoped materialization

Ontology projection work carries the selected project branch through every
materialized entity, relationship, contribution, row, unresolved target, and
time-series write. A projection envelope whose recorded branch differs from the
selected branch is rejected before any write begins. Branch-created graph
records also create project-branch changes so review and merge surfaces can see
the complete output. Raw bulk-copy paths follow the same contract; they may not
silently create Main-owned records while a feature branch is selected.

Revision activation validates the selected branch's visible relationships and
entity endpoints, including inherited Main rows that have no branch replacement.
Replaced or deleted Main relationships and unrelated branches do not participate
in integrity checks or merge holdback. Suppressing a redundant inherited
specialization relationship creates an audited branch working copy; it does not
change Main. Visible archived endpoints still block activation.

Activation closes merge chains only when traversal reaches a terminal canonical.
Cycles, members leading into a cycle, and paths that hit the 64-hop bound retain
their existing membership decisions; the last visited member is not promoted to
a canonical. A later repair can resolve a previously depth-limited path after
its suffix has been closed. This preserves malformed evidence rather than
certifying it as repaired. Chain writes roll back with a failed activation.

A branch keeps its own active revision
(`project_branches.active_entity_graph_revision_id`); activating a branch
revision never moves Main's pointer (`projects.active_entity_graph_revision_id`),
and a branch that has not activated one reads Main's. The entity read-model
rewrite of a branch revision writes only the branch's own entity rows; a Main
entity it resolves is hidden on the branch by its membership, so Main's view
does not change before a merge. A merge carries the branch's revisions and
memberships to Main only when the branch's head descends from Main's active
revision, and leaves the rewrite of Main's entity rows pending for the next
resolution run (`docs/architecture/project-branch-layered-main.md`, identity resolution).

Identity contracts may name an entity property as a hard or weak namespace.
When that property exists on the configured entity type, claim backfill reads
the value directly from entity properties. Misspelled or absent configured
properties fail during contract registration instead of producing a zero-claim
resolution run.

For tabular mappings without an explicit identity-resolution declaration, only
columns matching a registered identity namespace or alias imply a shared
entity-unique claim. Other identity columns form a composite key scoped to the
source asset. A mapping that needs a custom cross-source identifier must declare
its namespace, column, and role explicitly.

## Composite keys

A composite key is a deterministic identity rule: entities of the contract's
type whose values agree on every component of one key merge, with no scoring.
Keys live in the contract's `composite_key_config` (MCP
`create_entity_resolution_contract` and `update_entity_resolution_contract`,
or `POST /api/admin/entity-resolution-contracts` and
`PATCH /api/admin/entity-resolution-contracts/{contract_id}`).

```json
{
  "keys": [
    {
      "name": "email_and_name",
      "scope": "project",
      "components": [
        {"kind": "identifier", "namespace": "email"},
        {"kind": "property", "path": "full_name"}
      ]
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `name` | Unique within the contract. Default `composite_key_<n>`. |
| `role` | `entity_unique`, the only role. Optional. |
| `scope` | `project` or `source_asset`, described below. |
| `components` | 1 to 8 component objects. |
| `source` | Set by Lodge on keys compiled from a tabular mapping. Omit it on keys you declare. |

Component kinds:

| `kind` | Other fields | Value compared |
| --- | --- | --- |
| `identifier` | `namespace` (registered, such as `email`) | The entity's identifier claim, normalized for the namespace. |
| `property` | `path`, optional `allow_blank` | The entity property at `path`, trimmed with runs of whitespace collapsed, compared exactly (case-sensitive). |
| `source_locator` | `path`, optional `allow_blank` | The source row locator at `path`. |
| `source_asset_kind` | none | The entity's source asset kind. |
| `source_asset_id` | none | The entity's source table or asset. |
| `source_materialization_id` | none | The materialization that wrote the entity. |
| `related_entity` | `relationship_type` | The one record the entity links to now through that relationship, after merges. |

`path` is a dotted string (`"full_name"`) or a list of keys
(`["address", "postal_code"]`). An entity missing any component value is left
out of that key. With `allow_blank: true`, a present but blank value matches
other blanks instead.

`related_entity` recognizes one record whose own values are spelled
differently in each source but link to the same thing. An athlete's
basketball record entered as "Matt Larkin" in one sheet and "Matthew Larkin" in
another becomes one record once both link to the same person:

```json
{"keys": [{"name": "same_person_same_sport", "scope": "project",
  "components": [{"kind": "related_entity", "relationship_type": "athlete_record_for"},
                 {"kind": "property", "path": "sport"}]}]}
```

Pair it with whatever separates the several records one thing may have (the
sport above): alone, it merges every record linked to the same thing. The link
runs from the entity being resolved to the related record. An entity linked to
no record, or to several different ones, is left out of the key. The project
must define the relationship type, and only a contract for one entity type can
use the component: under the wildcard contract, an invoice and an agreement of
one customer would match.

A key holds at most one `related_entity` component, and a contract at most four
such keys, because each one reads the project's links again after every refresh.
The evidence of a matched pair says "same linked record" and never names the
record, since a person who may read the pair may have no access to it.

`max_divergent_composite_key_blocks` counts the blocks that show a key is not
unique. For a key confined to one source that is every block whose rows differ.
For a key that crosses sources it is only the blocks where one source contributes
two different rows, because rows of different sources always differ.

### Scope

- `project` matches entities across every source in the project. Use it for a
  value every source carries that means the same thing everywhere: an email, a
  national ID, a name plus birth date. This is what links the same person in
  five source tables.
- `source_asset` matches only within one source table. Lodge adds a
  `source_asset_id` component, so equal values in two tables never pair. Use it
  for row IDs and other values that repeat between unrelated tables. The key
  needs at least one component besides `source_asset_id`.

When `scope` is omitted, Lodge picks it from the components: `source_asset` if
any component is `source_asset_id`, `source_materialization_id` or
`source_locator` (values that differ per source), otherwise `project`. The
stored contract always states the scope it applied.

Keys compiled from a tabular mapping default to `source_asset`, because mapping
identity columns are usually row IDs. A mapping makes its key cross-source with
`"scope": "project"` in `identity_resolution.composite_keys` (or
`identity_resolution.default_scope`).

A mapping declares identifier claims in `identity_resolution.identifier_claims`.
Each claim names a registered `namespace` and the `column` (alias
`source_column`) that holds it, and may set `role`, `confidence`,
`conflict_scope` and `use_as_composite_component`. The column must be an
identity column or a mapped property column. Any other key in a claim or in
`identity_resolution` is rejected. A namespace named after the property its
column maps to is registered when the mapping is approved. Claims that declare
no `entity_unique` or `weak_signal` role keep the key the identity columns
produce, unless `identity_resolution` sets `composite_keys`,
`composite_from_identity_columns` or a `strategy`. The mapping editor's Known IDs
list on the identity step adds, edits and removes these claims. Opening and
saving a mapping in the editor writes back every `identity_resolution` key and
every other mapping key the editor does not show, unchanged. A mapping that
gains its first claim in the editor also gets
`composite_from_identity_columns: true`, which keeps the same-table key its
identity columns already produced.

### Keys survive materialization

Every materialization recompiles the keys its mappings own (`source.kind` is
`tabular_mapping`). Keys declared on the contract itself are carried forward. If
a mapping later compiles a key with the same name, the compiled key keeps the
name and the contract's `metadata_json.shadowed_declared_composite_keys` lists
the declared key it replaced.

### Run report

Every run records each key's reach under
`metadata_json.candidate_summary.composite_key`: per key, `scope` and
`matches_across_sources`; and in `scope`, the per-source and cross-source keys,
`warnings`, and, when any key matches only within one source, the number of
sources the entity type spans (`entity_sources`) and the entities with no source
asset. Run reads (`get_resolution_run`, and `get_resolution_run_detail` for the
workspace agent) lift those warnings to the top-level `warnings` list, next to
the blocked-activation-gate and missing-embedding warnings. A composite-key
warning appears when:

- keys that match only within one source exist and the entity type spans
  several sources, so those keys never link entities across sources;
- such keys exist and some entities have no source asset, so they never match
  those entities;
- a key states `scope: "project"` but holds a per-source component, so it still
  matches only within one source.

### Validation errors

Each rejected key names the field at fault (for example
`composite key 'email_key' components[0] identifier component requires a
namespace`) and ends with the expected shape above. Unknown fields are refused,
not ignored: `columns` belongs to a tabular mapping's composite key, and a
contract key lists `components`. An update replaces the whole `keys` list, so
send back every key you keep.

## Stable-identity consolidation

Tabular source identities are durable across temporary absence. When a row is
removed, Lodge archives its materialized entity and removes the current
contribution; if the same mapping and DataTable identity later reappears in the
same tenant, project, and branch, materialization revives the original entity
UUID instead of minting a replacement. Ambiguous archived duplicates fail
closed and require repair rather than selecting an identity by accident.

Legacy duplicate materializations can be consolidated into an existing
canonical mapping with the guarded operator command below. It is dry-run by
default and requires exact keeper mapping, duplicate mapping, identity
property, identity count, and duplicate count assertions before it can mutate
data:

```bash
python -m backend.scripts.ontology.ontology_stable_identity_consolidate \
  --project-id <project-uuid> \
  --entity-type athlete \
  --identity-property roster_id \
  --keeper-mapping-id <canonical-mapping-uuid> \
  --duplicate-mapping-id <duplicate-mapping-uuid> \
  --expected-identity-count 204 \
  --expected-duplicate-entity-count 204
```

Repeat `--duplicate-mapping-id` for each duplicate source and pass `--apply`
only after inspecting the plan. The transaction preserves the canonical UUID,
merges duplicate properties into it, rewires dependent relationships and
lineage through the audited entity-merge service, deletes the duplicate
entities, and verifies exact one-per-identity cardinality before committing.
Planning fails when an active or merging project branch has entity overlays for
any member of the asserted cohort. Resolve those branch edits first; moving
Main beneath a live copy-on-write row would otherwise leave the branch reading
stale or archived identities.

Entity lineage reads resolve the active canonical component before walking the
asset graph. Sources attached to any merged member therefore appear on the
canonical entity, with identical asset-level edges grouped together. A manual
merge inside a project branch copies inherited lineage onto the branch keeper
and leaves the Main edges unchanged.

Branch inspection reports unsettled archived entity overlays explicitly. For
unstaged graph edits that have never been committed, the agent can use
`control_project_branch` with `action: discard_uncommitted` and exact change
IDs, or `all_matching` constrained to `entity`, `relationship`, and/or
`ontology_operation` (branch-owned operation runs). The discard restores
inherited Main visibility, refuses staged or committed work, and requires the
uncommitted relationships and operation runs that point at a discarded entity
to be discarded in the same call.

Wildcard candidate generation normally honors enabled concrete source
contracts: `deterministic_only` types bypass learned scoring and `disabled`
types are excluded. A wildcard contract may set
`metadata_json.score_deterministic_source_contracts` to `true` when the
wildcard learned policy intentionally owns types whose concrete contracts are
generated as deterministic-only. This never overrides an explicitly disabled
source contract.

Accepted edges are evaluated in descending confidence before decisions are
written. An edge that would collapse an accepted relationship into a canonical
self-loop is held for review instead of invalidating the entire revision.
Cross-type components select the most specific supported type in the rigid DAG
before mention and source support break ties. Relationship integrity is checked
again at activation as the final fail-closed boundary.

An automatic learned decision attached only to an inactive revision is staged,
not immutable. A corrected later run may supersede it; accepted decisions that
reached an active revision and manual terminal decisions remain protected.

## Human decisions are durable

A person's merge or cannot-link is accepted or rejected, protected, and not
`auto_applied`. Only another person's explicit decision changes it. Every
rejection a person records is protected.

- A resolution run never writes over one. A wildcard (`'*'`) run that meets a
  pair a person decided under the concrete type links its candidate to that
  decision instead of writing a second row. The database refuses a second row
  for a pair a person decided, in any keyspace, through the
  `guard_entity_resolution_human_pair` triggers.
- A branch merge never carries a branch decision over a person's decision on
  Main, in either keyspace. Readiness reports the pair as a conflict. Within
  the branch, a person's decision wins the pair over any automated one,
  whatever their times.
- A restart from source (`restart_project_from_source`) keeps every person's
  decision and the physical merges they made. To discard them, a person sets
  `discard_human_decisions` to their exact current count. A stale count is a
  409 and resets nothing. The worker checks the count again before deleting.
- A merge (manual, bulk, review accept, or agent correction) that would join
  two entities a person kept apart, directly or through what either already
  absorbed, is refused and names every blocking decision. The admin API
  answers 409 with code `protected_cannot_link`. A signed-in person may repeat a manual merge naming each decision
  in `override_cannot_link_decision_ids`. The override supersedes the
  cannot-links it crosses, records the person, and emits
  `entity.resolution.decision.cannot_link_overridden` with the prior state.
  API keys, agents and service accounts cannot override or discard.

## Survivors are elected once

A cluster's survivor is the id every other record holds. Once an entity is the
survivor of a cluster it stays the survivor until a person's decision changes
the cluster. Mention and document counts grow with the data, so they decide a
cluster only when it is new.

Each revision records its elections in `entity_graph_revision_elections`, one
row per cluster the revision touched, keyed by revision and survivor. Like
membership rows they are deltas: a cluster the revision did not touch keeps the
row of the nearest ancestor that did. Activation writes the rows after
self-loop holdback and chain closure, so they describe the final memberships.
Each row carries a reason:

- `inherited`: the survivor was already a canonical end of the election
  source's memberships. The row keeps the original decision and
  `elected_in_revision_id`, so the first reason is not lost.
- `human_decision`: a person's accepted decision names the survivor as its
  keeper and the survivor is not inherited.
- `ranked`: neither. The compiler chose it from the decision's winner or from
  the ranking below.

What uses the record:

- A new revision inherits its parent's survivors. A component that contains an
  existing survivor keeps it, unless a decision's chosen keeper elects
  another member. That member's inherited row still names the old survivor,
  so the child writes it a self override.
- A restore adds pairs, so it compiles a child of the active revision that
  replays only the restored decisions. Every merge the active graph holds
  stays as it is, and cannot-links are checked only for the restored pairs:
  a restore refuses when one of them is ruled distinct, and when the result
  would not hold every restored pair. A batch restore's `retained_decisions`
  counts the restored pairs it applied.
- An operator repair replays every accepted decision into a parentless
  revision. It names the repaired revision in `election_source_revision_id`
  and keeps that revision's survivors. The source must be a revision of the same project and tenant in Main or the current branch, or the compile fails with `IdentityResolutionError`. It takes the component path, because the
  pair fast paths know only the parent's memberships.
- A checkpoint has no parent, so `create_checkpoint_entity_graph_revision`
  copies the source's effective elections into it, with their reasons and
  provenance. Activating a checkpoint records nothing. A checkpoint never ranks.
- A restart from source deletes the derived revisions and their elections
  together. A person's keeper survives it as `winner_entity_id` on the kept
  decision, and any replay of that decision honors it.

Narrowing runs in this order when a component has more than one candidate: a
keeper a person chose that is also a recorded survivor, then any keeper a
person chose, then the recorded survivors, then everyone. Ranking decides what
is left. It therefore decides a new cluster, or a choice between two clusters
that were each already settled.

A person changes a survivor with a decision that names a different keeper, for
example a manual merge of a new entity into the cluster with the new entity as
keeper. The old survivor becomes a member in the same revision. It answers to
the new survivor through the ordinary membership redirect, and so do the
members it held. No run, rebuild, checkpoint or count change does this.

### One ranking

`backend/modules/ontology/identity_resolution/revisions/survivor_ranking.py`
holds the only definition. In order, the smaller key wins: relationship
penalty (typed relationship roles the candidate's type cannot fill), then
deeper type, more mentions, more source documents, older `created_at`, and the
entity id. The component path builds its Python key from that tuple. The
disjoint-pair fast path (`revision_fast_pairs_sql.py`) builds its SQL row
comparison from the same tuple, with type depth and a per-pair requirement
penalty computed in SQL from the type DAG that the Python path reads. The
penalty scan runs only for pairs of different types, where it can differ.
`backend/tests/integration/misc/test_recorded_survivor_elections.py` elects the same
inputs through both paths, including type depth and the relationship penalty,
and compares the two orders on random rows. Change the tuple and both paths
change together.

Elections are written with set-based SQL in `survivor_elections.py`. When the
source revision's effective set is persisted, "already a survivor" is one probe
of `entity_graph_effective_memberships` by revision and canonical, and each
survivor's earlier election is one probe of the survivor index, so the cost
follows the clusters a revision touched and activation on a project with
hundreds of thousands of memberships adds one statement per revision. The
table keeps `survivor_entity_id` as a soft reference, so deleting an entity does
not cascade through every revision's record.

## Operator correction and training lineage

Each learned review decision preserves the model's predicted outcome,
confidence, and complete prediction metadata separately from the operator's
resolved outcome. A matching operator decision is recorded as `confirmed`; an
override is recorded as `corrected`; and an automatically applied terminal
decision is recorded as `auto_applied`. Reopening a decision clears its prior
resolution fields without erasing the original model prediction.

The admin decision queue shows the model outcome and confidence before review.
Its correction export streams complete JSONL records for the selected project,
including both entity snapshots, prediction metadata, resolved outcome,
operator note, and reviewer timestamp. The export is project- and tenant-scoped
and can be restricted to corrections only. These records are training inputs,
not automatically promoted gold; normal dataset intake and certification still
apply.

Automatic M3 acceptance is revision-backed and non-destructive. From the
accepted decision queue, an operator can repair a bad merge by marking that
decision corrected and distinct. Lodge then recompiles the full active
canonical graph from its attributable accepted decisions without the corrected
edge and activates the replacement revision in the same transaction. Other
valid accepted decisions remain applied, while entities split by the repair
become independently active again.

Repair fails closed when an effective merged membership lacks source-decision
provenance. Every merge, manual or automatic, is a revision membership, so
every merge can be repaired this way. Records from before the physical merge
was retired keep their non-reversible label and cannot invoke automatic
repair.

The repair command queues an entity-resolution worker run rather than rebuilding
inside the HTTP request. It appears in the existing run strip with durable stage
progress, uses the renewable resolution lease, and supports the existing cancel
control. Repeated repair requests for the same decision reuse its queued,
running, or cancelling job.

## What a merge keeps

A merge never moves, rewrites, or deletes a fact. The merged-away entity keeps
its row (archived on Main, hidden by its membership on a branch), and every
fact stays on the entity that recorded it. Readers of the survivor follow
membership and show the members' facts.

One access rule decides which members a survivor may show. A member qualifies
when it has no record requirement of its own or exactly the survivor's.
Otherwise its facts stay on the member, so a restricted duplicate never shows
its values to everyone who can read an open survivor. A member the caller
cannot read never qualifies. `backend/modules/ontology/entity_survivors.py`
holds the rule: `foldable_members_of` and `ids_answering_for` for readers,
`fold_targets` for writers placing a new fact about a merged-away id.

How each kind of fact reaches the survivor:

- Properties and aliases are derived at activation (see "Splits restore"
  below). The survivor wins every conflict and members fill gaps in id order.
  Tabular time-series classifications are the one union: the survivor keeps its
  `_tabular` object, and its `time_series_properties` list gains every member's
  series.
- Profile edits (user overrides, action writeback) fold through
  `lodge_fold_entity_profile_edits` after activation. The function applies the
  same access rule and leaves the survivor's profile stale for the next reader
  allowed to rebuild it. A person merging must be allowed to write the
  survivor and every member that folds. The resolution worker folds as the
  system.
- Relationships, contributions, identifier claims, time-series observations,
  and lineage read through membership. Replays of one source assertion
  recorded on several members show once, and a limited read fills its limit
  after collapsing them.
- Comments, notes, tags, custom fields, glossary terms, avatars, pins,
  bookmarks, and notification subscriptions read through the same rule.
  Removing one through the survivor removes it from every member it was shown
  from, so it does not reappear.
- Operational state is the survivor's own row when it has one. Otherwise it
  is the most recently updated foldable member's. The survivor takes that
  state over on its next transition without re-entering its initial state.
  Run history and idempotency cover the survivor and its foldable members.
- Site models, geometries, frame claims, and spatial evidence present on the
  survivor through `backend/modules/ontology/spatial/merged_identities.py`.
- Access grants, share links, and embed tokens stay on the member. A grant on
  a duplicate never widens into a grant on the survivor.

`backend/modules/ontology/entity_fact_registry.py` declares every column that
can hold an entity id and how a merge treats it. The contract test
`backend/tests/contracts/ontology/test_entity_fact_registry_contract.py`
derives those columns from the schema. It fails when a column is undeclared or
stale, or when a carried fact names no importable reader. A new table that
stores entity ids must declare its behaviour before it can merge.

Every activation also proves it kept those facts
(`backend/modules/ontology/fact_parity.py`). After staging, it counts the rows
each registry column attaches to every entity whose survivor changes, along
with the old and new survivors. It counts again before it commits.

- Read-through facts and access grants must keep exactly their count on each
  entity.
- Folded profiles may only grow.
- Any other change aborts the activation and names the table, the entity and
  both counts.

The decision path runs the same check around the profile and marking folds.
Historical logs (events, notifications, branch ledgers) only grow. The tests
check them with `include_history=True`. The runtime gate leaves them out
because several have no index on the entity column, and counting them costs
seconds per activation on a large project.

## Splits restore

A split is a revision that no longer holds a membership an earlier revision
did. It returns every fact to the entity it came from, and it takes out of the
survivor what the merge copied in.

Activation does not accumulate member values into the survivor's stored row. It
derives them. `backend/modules/ontology/identity_resolution/revisions/revision_derived_survivors.py`
recomputes each survivor whose membership changed in the activation: the
canonicals of every pair the revision added or released against the previous
revision, staged in `tmp_entity_graph_affected_survivors`. When the previous
revision's rewrite never ran, the recompute covers every new canonical and
every entity that still holds fold provenance. It never recomputes the rest of
the project.

`entities.fold_provenance` records, for each property, alias, and time-series
name a recompute folded, the member it came from and a hash of the value as
folded. A recompute works in three steps:

1. Strip the entries whose stored value still hashes the same and whose member
   row still exists. A value the survivor was given by its own source since the
   merge stays, and so does a value whose member was purged, because nothing
   else holds it.
2. Fill from the current members that pass the access rule, in member id
   order. The survivor's own value wins. The first member by id supplies a name
   that two members share.
3. Record what step 2 filled.

Recomputing is idempotent and does not depend on the order merges arrived in.
A member that left the cluster contributes nothing to step 2, so its values and
aliases leave the survivor. A remaining member that lost a gap to it fills the
gap. The member's own row is never touched, so it gets back exactly what it
had.

Two other copies are recorded in the same column under `profile:` keys, so a
split can take them back out:

- The profile edit fold records which survivor edits each member filled. When a
  split releases the member, `lodge_unfold_entity_profile_edits` removes those
  edits while the survivor still holds the folded value, and refolds the
  remaining members into the gaps. An edit the survivor has since changed is its
  own and stays.
- A value released on a member after the merge (migration 0799) gap-fills the
  survivor and is recorded the same way as a folded property.

Merges made before migration 0803 recorded no provenance. A split of one of
those memberships returns the member's facts, but values and aliases already
folded onto the survivor stay there, as they did before.

Markings copied onto the survivor by `copy_marking_sources` are not removed by
a split. Removing a marking is a governed act: it needs the key's current
removal authority, and a sealed key needs the sealed removal approval. A split
that withdrew them on its own would let a person without that authority
declassify the survivor. The copies stay until someone with that authority
removes them, so a survivor is never less protected after a split than before.

### Archive reasons

`entities.archived_reason` says why a row is archived. Activation writes
`merge` for the members it retires. Archiving through the entity lifecycle
writes `user`. A cleanup that archives a record because its last source left
writes `source_removed`. Other system archives leave it empty. A split restores only the released members archived with `merge`, so an
entity archived on purpose before the merge stays archived. A trigger clears
the reason whenever `archived_at` is cleared, so a live row never carries one.
Migration 0803 backfilled `merge` onto archived members of each project's and
branch's active revision.

### A survivor's sources

Every sheet row and document keeps its evidence on the entity it first
produced, so a survivor's sources are its own evidence plus its members'. A
source removal (a vanished sheet row, an unreadable sheet, a deleted document, a
purged mapping or connector)
archives a survivor only when no record in its group has evidence left
(`revisions/survivor_sources.py`). Otherwise respelling a person on one sheet
would remove them while other sheets still list them, and every link that
resolves through the merge would find nothing. The survivor goes with its last
member's source.

A source removal states `archived_reason = source_removed`. A later sheet sync
that lists a member of a survivor archived for that reason restores it. A
document or a row agent that names the person again makes a new record, which
resolution merges as any other. A record
archived for any other reason, or before reasons were recorded, is never brought
back by a sync.

## Ids never vanish

Every entity id Lodge has issued resolves to the entity itself, to the entity
it was merged into, or to a tombstone that records why it ended.
`resolve_entity_ref` and `resolve_entity_refs` in
`backend/modules/ontology/entity_refs.py` answer for one id or many with a
fixed number of queries:

- `Live`: the id names an entity the caller can read.
- `Redirect`: a merge made the id a member. The survivor comes from
  `entity_survivors.survivor_ids`, the one walk over revision membership, so a
  redirect follows the active revision of the branch in scope.
- `Deleted`: the row was hard-deleted. The tombstone carries the reason, the
  successor when one took over, the actor and the time.
- `NotFound`: nothing the caller may learn about. A hidden entity and a missing
  one answer the same.

Hard deletes of an `entities` row are rare because deleting an entity through
the API archives it and a merge keeps the member's row. The paths that do
delete a row are the branch merge (the Main entity a branch deleted), discarding
a branch's uncommitted entities, and purging a branch. Each calls
`tombstone_entities` in `backend/modules/ontology/entity_tombstones.py` with a
reason (`deleted_by_branch_merge`, `branch_change_discarded`, `branch_purged`)
immediately before the delete, in the same transaction. A working copy's
tombstone names the Main entity it replaced as its successor. Deleting a
project or a tenant removes its tombstones with it, because no id is left to
resolve against.

A tombstone is served only to a caller who could have read the entity, and only after
the project's export-control and IRB gates (`enforce_entity_content_read`) pass; a blocked caller
gets the compliance error, not the tombstone. It
snapshots the entity's record requirement (`access_tuple_id`) when it is
written, and a read policy on the table tests it the way the entity's own
policy does. It also records the owning branch (`owning_branch_id`, null for
Main) and is served only while that branch is selected. The read path then
applies the whole-record operation restrictions to the deleted id, `embed`
for a public reader included, before it answers. Anyone else gets `404` or
`not_found`.

A redirect is honoured only when the requested id passes the same check a live
read applies (its record requirement, markings and operation restrictions, or
its tombstone's for a deleted member) and the survivor is readable too. A
member the caller cannot read never reveals its survivor, and a readable member
whose survivor is hidden answers `404`. `answer_refs` in
`backend/api/ontology/entity_ref_reads.py` holds these rules for both reads.

A survivor cannot be hard-deleted while live entities are merged into it,
because `canonical_entity_id` is `ON DELETE SET NULL` and the members' redirect
would become nothing. `tombstone_entities` locks the rows (`FOR UPDATE`, in id
order, so a merge in flight is either counted or waits), then counts members
the active revision chain redirects to the survivor: the selected scope's active
revision and Main's, found with `entity_survivors.members_of`. Inactive and
superseded revisions never block a delete, because no read redirects through
them. Members deleted in the same call, and members that already have a
tombstone, do not count, so a whole cluster can be deleted in one
call. It raises `SurvivorDeleteRefused` naming each survivor and its member
count otherwise. A branch purge deletes entities that nothing is merged into
first, so a batch boundary cannot strand a survivor behind its members.
`backend/tests/contracts/ontology/test_entity_tombstone_contract.py` scans the
backend and fails for any new delete that neither calls the writer nor is
listed with the reason it cannot reach an entity row.

Reads follow the same contract:

- `GET /ontology/entities/{id}` of a merged-away id returns the survivor with
  `requested_id` (the id asked for) and `redirect: true`. A deleted id answers
  `410` with `code: entity_deleted` and the tombstone (`reason`,
  `successor_id`, `deleted_at`). Without `project_id` the project is taken from
  the entity or its tombstone.
- The other by-id reads follow the same contract through `read_entity_ref` and
  `read_history_targets` (`backend/api/ontology/entity_ref_reads.py`,
  `entity_history_access.py`): `/entities/{id}/relationships`, `/timeseries`,
  `/timeseries/{property}`, `/timeline`, `/lifecycle`, `/operations`,
  `/property-sources`, `/properties/{name}/provenance` and the network entity,
  neighbors, brief and timeseries-snapshot reads. The two body-id batches
  (`/entities/relationships/batch`, `/entities/timeseries-snapshot/batch`) resolve their ids with
  `batch_ref_entries` and return `refs`. Reads that select by body ids (entity page related cohort,
  relationship traverse start ids, geo tracks, object states and state history) use
  `resolve_selected_ids`: one resolver call, merged ids replaced by survivors. The entity is found in its
  owning project, which the caller must hold read in, on that project's Main
  when the selected branch belongs to another project (`owner_main_scope`).
  `backend/tests/contracts/ontology/test_entity_by_id_reads_contract.py` scans
  every GET route with `{entity_id}` in its path and fails for one that reads
  the id without the resolver.
- `POST /ontology/entities/batch` keeps `items` and adds `refs`, one entry for
  every requested id in request order: `live`, `redirect` (`entity_id` is the
  survivor, whose row is in `items`), `tombstone` or `not_found`.
- The Python and TypeScript SDKs expose the refs as `resolve_entities` and
  `resolveEntities`. `get_entities` and `getEntities` still return rows only.

Revision activation fails with `IdentityResolutionError` when a merge cycle or a
chain deeper than 64 hops would leave a member pointing at an entity that is
itself merged away (`revision_chain_closure.py`). The closure pass that re-points chains also
reports the members it could not resolve, so the check adds no query. The
revision is not activated. Retract one decision in the cycle or merge the chain's members into
its end directly.

## Ledgered edits and the rebuild comparator

The entity layer is a function of source contributions, human edits and the
decision ledger (guarantee G3). Source contributions were always rows. Edits
made in Lodge used to live only on mutable rows, so they are rows too.

### The edit ledger

Edits are rows of `ontology_entity_contributions` with a source kind of
`human_edit` or `operation`. `source_asset_id` and `canonical_entity_id` are the
entity the row is about, `write_scope` is the layer, and `contribution_key` is
the field. A later edit of the same field replaces the row, so the table keeps
the latest value with its actor and time. History stays in property provenance
and the audit log.

| Kind | Scope | Key | Payload |
| --- | --- | --- | --- |
| `human_edit` | `profile` | `display_name`, `summary`, `aliases`, `property:NAME` | value, actor, time |
| `operation` | `action` | the property name | value, run, actor, time, whether a human override suppressed it |
| `human_edit` or `operation` | `create` | `create` | the name, properties, context and document a record was created from, whole |

`EntityProfile.user_overrides` and `EntityProfile.action_writeback` are the
read-model copy of these rows. Writers record the row in the same transaction
that updates the copy: `update_entity_profile_overrides`,
`apply_action_writeback`, `create_entity` (for every record not created by
source projection, whose contribution row is already the record) and the
current-profile receiver `lodge_patch_current_profile`, which writes the
ledger in SQL so an edit to a record with withheld values is ledgered without
reading them back. `entity_ledger.fold` and the SQL twins
`lodge_ledger_user_overrides` and `lodge_ledger_action_writeback` compute the
two layers from the rows. A profile that has to be built again (pruned, or never
materialized) starts from them.

Ledger rows are not source evidence. Profile sources, identifier claims and
claim coverage read only rows whose kind is a source kind. Migration 0812
backfilled a row for every existing override and action write. Values a survivor
holds because activation folded them from a member (`profile:` entries in
`fold_provenance`) are not re-recorded on the survivor: they belong to the
member's ledger.

A ledger row carries the access of the values it holds. The restrictive policy
`lodge_edit_ledger_read` shows a ledger row only when the entity is visible to
the caller and the caller is not withholding a protected value of that entity
from itself, the rule that hides the entity's profile row.

Aliases, source documents and the mention count change in one atomic `UPDATE`
on the entity row (`core/ontology/registry/mention_counts.py`): aliases and
documents are sorted sets, and a document counts once. Two sessions merging into
one entity both count, and a mention applied twice changes nothing.

Properties and context are folded from the entity's mentions in a fixed order,
the contribution's `(created_at, id)` (`core/ontology/registry/mention_fold.py`).
A mention is a projected source contribution, or the `create` ledger row of a
hand-made record. On a conflict the earliest mention wins, falsy values survive
when no mention gave a truthy one, and context joins the segments of mentions
that are new to their document. `merge_entity(contribution=...)` recomputes the
names the arriving contribution touches and the context from all mentions, so
the stored values do not depend on arrival order. A value no mention explains
(written by another source) stays ahead of the mentions and is reported by the
comparator. A contribution that sorts after every other mention of the entity
cannot change a winner, so it is applied to the stored values alone: one read of
the newest mention (`ix_oec_canonical_created`) and the ledger read, however many
mentions the entity has. A contribution that sorts earlier than some mention, or
one projected again, folds all of the entity's mentions. Callers with no
contribution (operations, entity source facts) still append in arrival order. A person's `summary` replaces the context.

A branch working copy reads the ledger rows of the Main entity it was forked from
(`project_branch_changes.logical_resource_id`) and then its own rows, in
`load_ledger_rows`, `load_mentions` and the SQL twins
(`lodge_entity_ledger_rows`). A field the copy edited replaces the inherited row.

### The rebuild comparator

`backend/scripts/ontology/ontology_rebuild_compare.py --project-id UUID --actor-email EMAIL [--tenant-id UUID]
[--branch-id UUID] [--batch-size N] [--json] [--strict-origin]` rebuilds the project's
Main entities in memory and diffs them against `entities` and `entity_profiles`. It
exits 0 when rebuild equals live, 1 when anything differs, and 2 on unusable
arguments.

- It checks, for every entity, `user_overrides` and `action_writeback` against
  the ledger, and the fold entries of survivors against their current members.
  For entities with source contributions or a `create` row it also checks
  aliases, source documents, mention count, canonical name, properties and
  context, each by exact equality with the fold of the mentions. Survivors are
  compared without the values activation folded in from members.
- It checks the decision ledger against the active revision: every accepted
  decision joins its two entities, no protected rejection (cannot-link) is
  joined, and no membership names a decision that is not accepted.
- Entities with neither a ledger `create` row nor source contributions (tabular
  entities, and records created before migration 0812) have no inputs to rebuild
  their base fields from. They are counted as `unverifiable`, their profile layers are
  still checked, and `--strict-origin` makes them fail the run.
- It covers Main. `--branch-id UUID` covers that branch's entities plus the Main
  entities it did not fork, with working copies rebuilt from the inherited and
  their own ledger rows, and checks the branch's own decisions and active revision.

It is read-only: the run is one transaction, switched to read only before it
reads anything and rolled back at the end, so no statement it issues can write. It reads in keyset batches
of `--batch-size` entities (default 2000) and loads each batch's own rows only,
so memory does not grow with the project.

The report holds entity ids, field names, mismatch kinds and per-run keyed
digests of the live and rebuilt values. It never holds a stored value, and the
digest key is drawn for each run and not printed, so it cannot be matched
against guesses. The name of a protected property is printed as `<protected>`.
`--actor-email` names the operator the run acts as. Every statement carries
that person's identity, so row policies show the run exactly what they may
read, and a run with no identity would see no records at all. `--tenant-id`
defaults to the operator's tenant. Keep the output with the project's operator
logs.

## Durable state

Postgres is authoritative for execution state:

- `entity_resolution_runs` stores the root run, progress, pass manifests, and
  terminal result.
- `entity_resolution_run_leases` stores the renewable fenced worker claim.
- `entity_resolution_checkpoints` stores one manifest for each completed M3
  batch, Codex component packet, or candidate-generation partition.
- Candidate decisions and graph revisions are committed only after a complete
  pass succeeds.

Activation persists effective memberships for indexed profile and relationship
reads. When that saved set exists, both the recursive seed and the delta scan
are gated off; an empty recursive chain alone does not prevent PostgreSQL from
scanning unrelated revision rows. Invalidating the saved set restores the full
revision walk, preserving history and rollback semantics.

Object storage holds immutable gzip checkpoint artifacts under
`internal/entity-resolution/checkpoints/<project>/<kind>/<digest>.json.gz`.
The digest covers the complete rendered scorer input and pinned model contract.
The Postgres manifest records the object key, compressed-object SHA-256, row
count, producer run, and model metadata.

Checkpoint publication uses first-valid-writer semantics for a given project,
kind, and input digest. A Postgres advisory lock serializes concurrent writers.
If object publication completed but the manifest transaction did not, the next
writer validates and adopts that orphaned artifact by rebuilding its manifest;
it does not compare a nondeterministic retry's output bytes. A malformed,
identity-mismatched, or checksum-mismatched artifact fails closed and is never
silently overwritten or treated as a cache miss.

The configured object-storage backend determines physical location. Local
development uses the persistent Lodge object-storage root. Production uses the
configured S3-compatible bucket. Tenant-scoped and encrypted storage wrappers
apply to checkpoints exactly as they do to other application objects.

## Restart behavior

Workers renew their five-minute lease every 30 seconds. The scheduler checks
every minute for queued or running runs without a live lease and redispatches
them. A row lock and lease token ensure only one worker can claim a run. Every
progress write, checkpoint access, and pass commit is fenced by that token, so
an old worker cannot apply data after another worker reclaims the run.

Inline pass runs are subordinate to their root cycle. Root failure or
cancellation terminalizes active pass rows in the same failure transaction.
Scheduled recovery also terminalizes orphaned pass rows whose root is missing
or already terminal. The recent-runs API returns root cycles by default so one
operator action appears once; callers may explicitly include pass rows for
audit and diagnosis.

On restart, completed scorer items and candidate-generation partitions are
loaded from object storage and validated against their Postgres manifests.
Each SQL-blocking or embedding-ANN candidate list and its lane statistics are
also saved before scoring starts. An interruption during scoring reuses that
immutable input and the completed scorer packets without repeating retrieval.
Current terminal-pair exclusions are reapplied after loading the saved list. A
candidate partition includes its complete pair/action state, retained
candidates, counters, and lane statistics. The worker resumes at the first
incomplete SQL-blocking or embedding-ANN partition instead of enumerating and
scoring the pass from the beginning. Completed fixpoint passes stay committed
and appear in the root run's pass list. Work from an incomplete pass is
reconstructed from checkpoints and applied only when the entire pass reaches
its existing atomic commit.

A fixpoint pass compiles a graph revision only when it applies decisions: new
merges, or accepted merges the active graph has not materialized yet. It does
not compile a revision just because the active revision's stored membership
count drifted from the live graph, because a pass activates only revisions
that apply decisions, so that revision would stay inactive. Before this rule,
every pass on a drifted project added an inactive revision, and they piled up. The drift is repaired by the next activation
that applies decisions, or by
`backend/scripts/ontology/ontology_resolution_recompile.py --activate-revisions`, whose
single runs still compile the refresh revision and activate it.

Cycle status distinguishes a clean current candidate frontier from strict
historical completeness. A clean final pass can retire proposals from disabled
predecessor contracts even when an earlier pass was truncated. The root remains
incomplete until its full persisted pass history has no truncation or activation
gate failure and no current review decisions remain. Resuming a run never drops
those earlier pass conditions.

## Telemetry

The backend exports checkpoint hit/miss, checkpoint write/size, stale-run, and
recovery-dispatch metrics through the standard Prometheus endpoint. The M3
server exports request and pair totals, vLLM versus exact-fallback rows,
outcomes, request duration, phase time, errors, and active requests. Labels are
limited to fixed checkpoint kinds, result states, phases, and outcomes. Source
text and tenant, project, run, entity, and pair identifiers are prohibited from
metric labels.

Statistical field comparisons use the same configured `conflicting_property`
normalization and `value_aliases` as component validation. The scorer receives a
normalized comparison snapshot; persisted source values and the evidence shown
to the LLM judge retain their original values. Unknown aliases remain missing
comparison evidence, and required-fact validation still holds the merge.

The adjudicator order is M3, then the LLM judge, then people. The LLM judge runs
the model the contract names in `metadata_json.llm_judge_model`, else GPT-6 Luna
(`gpt-6-luna`, the resolution-judge default). It resolves that model on an
API-billed provider first (`openai`, then any other configured provider that
registers the same model id), because a resolution worker has no signed-in
user. The ChatGPT Codex login serves the judge only where that login is
available, which is a run a signed-in system administrator started. Every judge
request is admitted, limited and metered for the tenant the run belongs to.
When no provider can serve the default model, the judge falls back to the
preferred Codex model if one is available; every judged decision records the
model that judged it as `judge_model` in its prediction metadata. A model the
contract names explicitly never falls back: when it is unavailable, the run
holds. When no judge can run at all, the run reports the `human_review` engine. The optional
`binary_fs_scorer` stage must be explicitly enabled with named comparisons and
an acknowledged binary entity type. A descriptive `method` label does not enable
it. Only pairs outside its confident bands continue to the configured adjudicator,
under any `review_mode`. The former `binary_fs_scorer.undecided_pairs` setting
is no longer read: FS-undecided pairs reach review only when no adjudicator
exists.
Setting `binary_fs_scorer.decisions` to `"propose"` turns every FS verdict into
a review item carrying its lean, so FS only orders the queue. Proposals decide
nothing, so that mode needs no binary acknowledgement and agents may enable it.
The default, `"apply"`, lets confident verdicts merge and cannot-link.

Setting `metadata_json.pair_review` to `"all"` sends every candidate pair to
review: blocking still runs, and no M3, LLM judge or FS lane scores anything.
Without that setting, a run with no served M3 and no configured judge does not
refuse either: the pairs no model could decide land in review, and the run
reports the `human_review` engine. A pinned model that is unavailable still
holds the run.
A comparison field that is blank on either record adds no evidence: it neither
raises nor lowers the pair's match probability, so a sparsely filled field such
as email cannot hold back pairs that agree on everything else.
A comparison marked `"required": true` must agree (exactly or closely) for a
pair to be scored the same entity. A pair that disagrees on it, or lacks it on
either side, is deferred instead, however strongly the other fields agree. Mark
the name required on person rosters: there, blocking pairs teammates, and the
fitted weights can let a shared team and sport outweigh two different names.
Similarity for the close level splits values on whitespace. Set
`"split_on_punctuation": true` on a comparison to also split on punctuation, so
"Ashford-Bellamy" matches "Ashford Bellamy". Leave it off for codes where the
punctuation distinguishes values.
`"distinct_on_mismatch": true` (only with `"required": true`) turns a
disagreement on that field into a distinct verdict instead of a deferral, so
pairs with different names leave the review queue. A field blank on either side
still defers. Leave it off where nicknames or renames are common.
FS never calls a pair distinct when a similarity-scored field differs only by a
spelling variant: a character similarity of at least 0.85 (one edit in a value
of 7 to 13 characters, two from 14). "Theo Varniger" and "Theo Varninger" defer
to the adjudicator; "Marin Delacor" and "Maki Delacor" are still distinct.
Nor when one value is an abbreviated form of the other: split on whitespace and
punctuation, every token of the value with fewer tokens equals, or is a prefix
of at least 3 characters of, a distinct token of the other. "Illinois State
Univ." and "Illinois State University", "Wofford" and "Wofford College", and
"Alex" and "Alex Dorviger" defer; "University of Georgia" and "Georgia Southern
University" are still distinct, because "of" has no counterpart. This applies
with `distinct_on_mismatch` too. Fields compared exactly (`"close_threshold": null`) are identifiers and are
exempt. Every FS verdict records the scorer revision that produced it. A machine
rejection from an earlier revision is not terminal for a run that has M3 or the
LLM judge. The current FS re-scores the pair first: if it still reaches
distinct, the rejection is re-stamped with the current revision and stays
final, with no model call. Only a pair the current FS would now defer or merge
goes to the adjudicator, once, and its verdict replaces the old row. Without an
adjudicator the rejection stands. Rejections a
person made, and protected rejections, are never reconsidered.
Such a run does not wait for blocking to produce those pairs again: it reads
every stale rejection between two live, in-scope entities straight from the
decision table, as its `stale_fs_rejection` lane (5,000 pairs per shard), and
scores them like blocked pairs. The pass stats report
`stale_fs_rejection_pairs_added`. A pair one of whose entities has since been
merged away is not offered, and its rejection keeps standing.

### Bounded profile reads

Entity profiles resolve only the requested component before loading its
relationships. Repeated membership references are inlined so entity predicates
can use the persisted membership indexes; project-wide readers retain the
planner's normal materialization choice. Stored relationship candidates are
bounded by the component's endpoint IDs before scope, marking, and subject joins,
matching the existing bounds on compact relationship bundles. Pagination, totals,
valid-time filtering, and access controls apply to the same complete result set.

## Model startup in the workbench

M3 is available on demand and can stop its GPU replica while idle. First use or
use after idle may take around ten minutes to download the verified model and
warm its GPU kernels; this is a startup expectation, not a completion estimate.
Model Workspace shows readable deployment stages and a running elapsed time
while a prediction is pending. Prediction results separate the last model
initialization time from inference time. Resolution setup, run review, and the
scoring monitor explain the same possible startup delay. A waiting message does
not assert that a replica is currently warming; failures remain visible as errors.
