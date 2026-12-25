# Project branch merge as layered Main (design)

Status: accepted 2026-09-25; implemented. The layered merge is the only merge
path: the relabel merge and the five-table membership merge of
`docs/architecture/project-branch-membership-merge.md` (historical) are retired. It extends
merge-by-membership from five fact tables to every graph table. Its costs are
described for one very large branch: millions of entities, tens of thousands of edits.

## Why

Merge by membership made the five largest fact tables free, but a merge still
relabelled entities (23 indexes), identifier claims (18 indexes, 5 triggers) and
the rest of the graph at a few hundred rows/s. That rate is the database's
random-I/O budget, independent of batch shape, so merging a very large branch
could outlast the worker's 6-hour limit. Any merge that rewrites the branch is O(branch). Only a pointer change is
instant.

## Model

- **Main = base ∪ members.** A row of a *layered* table is Main-visible when
  `project_branch_id IS NULL OR project_branch_id = ANY(members)`, with
  `members` = `project_main_members.state = 'member'`, read inside the
  statement. Other tables keep `IS NULL`. A layered table's namespace column
  (`branch_scope_id` on relationship bundles and assertions) keeps the
  member's id too, so Main's namespace values are the zero UUID plus every
  member: scope it with the `*namespace*` builders in
  `core/ontology/branch_visibility.py` (`main_namespace_ids_sql`,
  `owned_namespace_ids_sql`), never `= <zero uuid>`. The branch visibility
  contract rejects the hand-written forms.
- **Every branch-scoped table has exactly one class** (in
  `core/project_branches/merge_classes.py`, enforced by
  `tests/contracts/access/test_merge_in_place_tables_contract.py`):

| Class | Merge semantics | Examples |
|---|---|---|
| `layered` | Accepted rows become Main by membership; everything else moves to the residual branch | entities, relationships, identifier claims, property values, profiles, embeddings, contributions, provenance, timeseries refs/sources, lineage edges, subject assignments |
| `relabel_at_merge` | Per-change relabel, bounded by the number of changes | type definitions, datatables and children, automations, files, mappings, projection runs, materializations, operation runs |
| `branch_history` | Never Main; purged after compaction. Each table states why Main never needs its rows (`core/project_branches/history_tables.py`); `REBUILT_ON_MAIN` names the caches Main recomputes on first use | session and job state, caches, leases, the branch's event stream |

Two planes carry `project_branch_id` without being branch-scoped, so they have
no merge class. The conversation plane (`CONVERSATION_PLANE_TABLES`) records
the checkout a turn ran under and survives purge. The unbranched plane
(`UNBRANCHED_PLANE_TABLES`: `usage_events`, `notifications`) holds tenant and person
facts: writes land on Main from every checkout, a CHECK constraint refuses a
label, every scope reads every row, and purge skips the table.
`backend/scripts/repairs/relabel_unbranched_rows_to_main.py` (dry run by default)
returns rows labelled before a table joined the plane to Main.

- **Invariants**
  - I1: after the flip, a member's rows in layered tables are exactly its accepted rows and their facts.
  - I2: no two Main-visible rows share a unique natural key (resolved at merge; adoption triggers prevent new ones).
  - I3: copy-on-write lands in the logical Main row, whose id never changes.
  - I4: a row's Main fingerprint does not depend on its label.
  - I5: Main-visible state is identical before, during and after compaction.
  - I6: a member branch takes no writes, and nothing purges it until compacted.

## Decisions

- **Edits of Main rows (copy-on-write)** are applied in place to the logical row,
  as today, but set-based: O(edits). The fact rebase runs in resumable batches before the flip.
- **Deletes** are hard-deleted in the flip, only for tombstones that hit a live
  row, usually a small fraction of them. Read-time tombstone shadowing
  (`project_main_tombstones`) is specified but reserved for merges with more
  than ~100K effective deletes.
- **Branch-created rows** (all layered tables) become Main purely by membership:
  zero writes.
- **Facts written on untouched Main rows** (no copy-on-write) are promoted
  (*D1*, accepted 2026-09-26: the branch is the source of record). A
  foreign-target registry (statement-level triggers with transition tables)
  finds them in O(changes); they stay labelled with the branch and become Main
  by membership. Per table (`merge_layered_foreign.policy`):
  - *replace* (a unique natural key: profiles, embeddings, object states, geo
    positions, time-series observations, entity, relationship and document
    contributions): the branch row wins; the flip deletes Main's row with the
    same key, reached from the registry through the target index and the key.
    A profile's edit layers (`user_overrides`, `action_writeback`) are a copy
    of the entity's edit ledger, copied when the branch built the row, so a
    Main edit made afterwards would be hidden by the promoted row. After the
    ledger merges, the flip folds it for every Main record whose profile the
    merge brings (registry targets and committed working copies) and, only
    where the layers differ, writes the fold and rebuilds that profile in
    place (`merge_layered_profile_layers`). Values a resolution survivor holds
    from its members, and values the ledger has no row for, are kept. Where
    the layers agree the branch row is left as the branch read it.
  - *append* (evidence without a unique key: identifier claims, property
    provenance): distinct evidence is appended; a branch row whose content
    (`EVIDENCE_CONTENT`: every column but ids, labels, timestamps and the run,
    materialization, contribution and transaction ids that differ per
    materialization) equals a Main row on the same target is evicted to the
    residual branch before the flip. Subject assignments a promoted claim
    derives beside Main's for the same value are deleted in the flip.
  - *in place* (the merge-in-place tables): unchanged; only a unique key led
    by the target is replaced.

  Lineage on untouched Main resources is not registry-tracked and still stays
  behind.
- **Residual** (uncommitted, excluded and skipped changes, and every CoW
  working copy) is evicted from the residual resource set and the registry
  through indexes, O(residual). This replaces heap scans.
- **Ledger hygiene:** the member's unmerged ledger rows move to the residual
  branch, so the member ledger describes exactly what merged.
- **Fingerprints** canonicalize the label of Main-owned rows to NULL, so stored
  fingerprints stay valid and compaction never changes one.
- **Adoption triggers** are generated from model metadata for every labelled
  unique key on a layered table (NULLS NOT DISTINCT on `project_branch_id`, or
  any key on a namespace column; partial keys only when limited by
  `col IS NOT NULL`), replacing the hand-written list in 0590. They are
  installed on the membership-visible tables only: a retained member's rows in
  the other layered tables keep its label without being Main's, and adopting
  one would send a Main upsert into a row Main cannot see. Widening visibility
  makes the drift test demand a migration that installs the rest.
- **Partial indexes:** the two Main-only entity indexes
  (`ix_entities_main_active_name`, `ix_entities_main_active_workspace_updated`)
  get `project_branch_id IS NOT NULL` twins (migration 0598). Name lookups keep
  the OR and plan as a BitmapOr of both name indexes. The arm builders live in
  `core/ontology/branch_visibility_arms.py`. Counts use `main_arms_sql`: a
  UNION ALL of the base arm and a member arm spelled as an `IN` semi-join,
  because an `= ANY(ARRAY(subquery))` arm is sized as an unknown array and
  plans as a sequential scan. Every member arm is gated by
  `ANY_MAIN_MEMBER_SQL` (a one-time `EXISTS` filter), so with no members it
  reads nothing whatever plan it got. The entity browser's ordered page reads
  each arm as its own ordered, limited query and merges them, so the member
  arm sorts only member rows; a keyed page
  (`main_owned_key_page`) joins `main_member_branches()` LATERAL so each member
  reads its own ordered slice. One member arm under `ORDER BY ... LIMIT` would
  walk every non-member branch row in the project's ordering.
  Member-bounded relationship reads likewise resolve their raw and canonical
  endpoints with parameterized primary-key lookups. Their lateral lookup keeps
  an `OFFSET 0` optimization boundary so a merge join cannot scan unrelated
  branch endpoints before applying Main visibility. Project-wide relationship
  reads retain ordinary joins. The zero-member acceptance gate checks both
  observed branch rows and endpoint index bounds, independent of UUID order.
- **Owner, not label, in natural-key matches:** a Main write that looks for its
  existing row (identifier claims on a rebuild) matches any Main row,
  member-labelled ones included, and keeps the stored label. Matching the raw
  label re-inserted every claim on the first Main rebuild after a merge and
  then revoked the member's copy.
  Entity-type counts (the entity facets' `entity_type` counts and freshness,
  and the workspace kind counts) read both arms index-only from
  `ix_entities_active_branch_type` (migration 0610): `(project_id,
  project_branch_id, entity_type)`, partial on `archived_at IS NULL`,
  INCLUDE `(tenant_id, valid_from, updated_at, id)`. It replaced
  `ix_entities_project_tenant_active_type`. The type facet also splits each
  arm by subject-policy governance, so only governed types run the per-row
  subject check. Name search (`ILIKE`) uses the global trigram index in both
  arms; a pattern too short for trigrams reads the heap in both arms.
- **Compaction** folds a member into base in heap order, in short throttled
  transactions paced by measured database pressure under an IOPS ceiling, then purges its branch history and marks it
  `compacted`. Correct at every batch boundary by I4, I5 and I2.

## Merge phases

Freeze → readiness (incremental, P8) → plan (residual set, registry, effective
tombstones, CoW remap) → pre-flip batches (evict, move ledger residual, rebase
CoW facts; invisible to Main, cancellable) → flip (member row, set-based CoW
apply, tombstone deletes, timeseries mapping replacement, by-reference relabels)
→ compaction and derived-state refresh.

For a very large branch, expect the pre-flip batches to take most of an hour,
the flip a few minutes, and background compaction days that nothing waits for.

## Implementation

Every merge run executes `modules/project_branches/merge_layered.py`
(`merge.execute_branch_run`). `enqueue_branch_run` still accepts a
`merge_mode` argument from older callers and ignores it. Merges run on
PostgreSQL only; there is no SQLite merge path.

- **One kind of member.** Every member is Main in every layered table
  (`branch_visibility`). The retired membership merge wrote members Main only
  in the merge-in-place tables; no
  deployment had one when it was retired. The merge still writes a
  `project_main_member_layers` row (0601) with each member, because the
  adoption triggers of 0602 (`families_v2`) adopt only such members outside
  the merge-in-place tables. Dropping that table needs a migration that
  reinstalls those triggers without the check.
- **Compare owners, not labels.** A member's rows keep its label, so Python
  code never decides Main by `row.project_branch_id is None` or by comparing
  two rows' labels. It asks `is_main_owned`/`is_owned_by`, stamps new rows with
  `owner_of`/`owner_of_label` (a member label would write into a read-only
  branch), and filters with `owned_by_clause`, `owned_by_dml_clause` or
  `same_owner_clause`. `test_python_branch_ownership_contract.py` rejects new
  hand-written checks; its allowlist names the ones on runs, scopes and
  non-layered assets.
- **Plan from the changes.** Unsettled ledger rows
  (`ix_project_branch_changes_unsettled`), working copies of any status
  (`ix_project_branch_changes_working_copies`), per-change commit entries
  (`tree_select(per_change_only=True)` over the two
  `ix_project_branch_commit_entries_*per_change` indexes) and the foreign-target
  registry. Pre-flip batches commit, so they re-read their slice from these
  instead of temp tables; the run report keeps the residual branch, the stages
  done, the rebase cursor and the rows the rebase must not undo.
- **Pre-flip stages** (`merge_layered_batches`): evict registry evidence that
  duplicates Main's (`merge_layered_foreign.evict_duplicate_evidence`); evict unsettled, excluded and skipped
  resources and every working copy with their facts and lineage; move the
  unsettled ledger to the residual branch; evict lineage recorded on resources
  the merge does not bring (untouched Main resources); rebase the facts of committed working copies onto their Main row.
  Cancel or failure runs `merge_layered_restore.restore_preflip` from the run
  release, which hands the branch back row for row.
- **Flip** (`merge_layered_flip`, one transaction): refuse a branch-created
  contribution whose natural key Main holds, after deleting the Main twins of branch facts on untouched Main
  rows and their duplicate subject assignments (D1); delete the Main twins of
  rebased facts; replace time-series
  publications per mapping (a branch publication labelled in another project
  is moved to the residual branch, never made Main); write the member row;
  promote a fast-forward identity-resolution chain (below); re-point every
  kept reference from a working copy to its Main row
  (`merge_layered_references`: relationship endpoints, contributions, lineage,
  relationship bundles' `source_entity_id` and `target_entity_ids` /
  `relationship_ids` arrays in array order, network workspace members and the
  promoted chain's memberships, deleting a twin that already names the Main
  row); apply graph edits set-based;
  run the per-change path for other resources (a committed operation run or
  site model child on an uncommitted entity copy resolves through the
  residual branch's ledger, `logical_resource_ids_for_branch`); hard-delete effective graph
  tombstones; relabel by reference (projection runs, operation runs,
  provenance operations, edge corrections, materializations counting member
  rows, property definitions); relabel the input snapshots of promoted operation
  runs to Main with their events (`promote_operation_input_snapshots`); move the run history (materialization and
  property-index runs) of every branch-created mapping to Main
  (`merge_mapping_runs`, one statement per table) so Main's next run of it
  starts from the branch's last certified run; move the succeeded entity
  extraction (`asset_graph_executions`, asset `entities`) of every promoted
  document to Main, a working copy's rekeyed to its Main id, and write it onto
  a finished Main execution of that document in place (a queued or running
  one keeps the key) (`merge_graph_executions`, two statements), so Main does
  not extract the document again; move the materialization
  events (`asset_materializations`) of every promoted non-graph asset to Main,
  a working copy's onto its Main id (`merge_materializations`, one
  statement), so the Library's "last materialized" and lineage staleness
  read the times the branch showed; promote resolution contracts, the
  settled resolution review (below) and annotations (`merge_annotations`:
  avatars, notes, custom field values, tags, pins, bookmarks, an asset's
  health metrics and quality rules and runs, the agent's conversation
  context assets and document workspace attachments never enter the ledger,
  so every branch row on a Main-visible asset is promoted, a working copy's
  id re-pointed at its Main row, and `ANNOTATION_TABLES` decides a natural
  key Main also holds: the branch's replaces Main's for avatars, notes,
  field values, health metrics and quality rules, Main's is kept for tags,
  pins and bookmarks; the branch's engagement plans move to Main with their
  merge gate cleared, an active one closed when Main runs one. The same
  table carries the history Main's readers use for promoted content: an
  automation's runs, run nodes, events and backfills (start-from-node reuse
  checks every reused output is visible), a connector's sync jobs, a
  transform's usage, verification dispositions, world snapshots and coverage
  evidence of promoted operation runs, object state transitions, extraction
  items parked for review, reviewed graph facts on Main entities (a branch
  decision replaces Main's open proposal) and projection policies);
  fence Main's realtime editor cache of every row the merge wrote content
  into (`realtime/collab_fence.py`, from `merge_children`: the stored Y.Doc
  is cleared, the materialized text and JSON reseeded from the row and
  `schema_version` bumped, so the next editor session opens the merged
  content and one opened before the merge is refused); mark Main's network
  projections of every layer stale (`invalidate_main_network_graph_projections`:
  the signature is replaced and the input watermark dropped, so the next
  build is a full one). Membership and eviction move no clock, so a refresh
  seeded by "inputs changed since the last build" sees neither a member's
  rows nor a working copy's departure, and a projection the branch built and
  committed reaches Main per change still holding its working copies. The merge
  itself is audited by its `branch_merge` provenance operation per asset and
  writes no materialization event: it produces no content.
  Promoting a resource changes only its owner and keeps `updated_at`
  (runs compare their completion against a mapping's or datatable's) and
  `archived_at` (a file or datatable the branch archived stays archived). A
  copy-on-write mapping edit carries no runs: the copy's runs and output are
  keyed by the copy's id, so Main's mapping re-materializes in full.
  `backend/scripts/repairs/repair_merged_materialization_baselines.py` applies the
  same carry to a branch merged before this.
- **Goldens.** The Main-visible state of the fixture, a sibling branch's view,
  and a follow-up branch that edits, deletes and adds on merged rows after Main
  upserted them are pinned by `golden/layered_merge_*_state.json`
  (`layered_goldens`, `test_layered_merge.py`). They were first recorded from
  the relabel merge and the layered merge reproduced them except where it is
  meant to differ: a fact a branch writes on an untouched Main row is promoted
  (D1), and in a unique-keyed table it replaces Main's value instead of
  standing beside it (I2). `test_layered_merge_foreign_facts.py` covers each
  policy, the review and report counts, a later branch, compaction and restore.
- **No relabel merge.** `test_no_relabel_merge_contract.py` rejects any
  production statement that sets `project_branch_id` to NULL on a layered
  table outside the compaction modules, in SQL or through the ORM.
- **Cost.** Writes do not depend on what the branch created: 24 rows for a
  branch creating 100 or 1,000 rows plus one edit (the flip: 7), against 93 and
  633 for the retired membership merge.
- **Before the plan** (`merge_layered_readiness`): a branch whose
  `foreign_targets_registered_at` is NULL (it wrote before the registry
  triggers, 0599) is backfilled first, in committed batches whose cursor is in
  the run report; the last batch marks the branch (0605; new branches are marked
  at creation, and `backfill_branch_foreign_targets.py` marks the branch it
  completes). Readiness adds `ledger_parity`: per layered resource table, the
  branch's labelled rows equal its live ledger rows less unsettled ones whose
  row is gone, counted from the tables' `project_branch_id` indexes and
  `ix_project_branch_changes_live`; a row written without a ledger row fails the
  merge with examples. The run records `readiness_xid`, the snapshot xmin at
  which readiness started. `foreign_facts` (informational, never failing)
  counts the facts on existing Main rows per table and policy ("1,200
  identifier claims on 1,200 existing Main entities"); it probes each fact
  table once per registered target (seconds warm, tens of seconds cold for a
  large registry), so the branch review API (`GET /branches/{id}/changes`, which must
  stay bounded) names the tables and policies only (`foreign_facts` and an
  informational check), one registry primary-key probe per fact table.
- **Flip re-check** (`merge_layered_recheck`): graph edits are applied only to
  Main rows with `age(xmin) > span` (the version readiness read). The guard is
  evaluated on the row version the UPDATE locks, so a Main write committed after
  the check is excluded too. Skipped rows are locked and compared with the
  entry's `base_fingerprint`; unchanged content is applied, a changed or deleted
  row raises `FlipDiverged`, the flip rolls back, the conflicts go to
  `report.flip_recheck` and the release hands the branch back. Non-graph edits
  lock and compare their Main rows before the per-change promotion.
- **Audit** (`merge_layered_audit`): one `INSERT … SELECT` of the graph edits'
  and deletions' `branch_merge` provenance operations and one multi-row insert
  of their `asset.branch_merged` events, equal to the per-change path's rows.
- **Restore** runs in committed batches (`RESTORE_STEPS`), with the step and
  cursor in the run's layered state, before the terminal write of a failed or
  cancelled run. A restore that stops is finished by the run's next execution
  or by the branch's next merge before it plans. Cancelling an unclaimed run
  with pre-flip work applied leaves it queued for a worker to restore.
- **Stored readiness (P8)** (`readiness_store`): every merge's readiness goes
  through `stored_branch_checks`. A passing verdict is stored per branch
  (`project_branch_readiness`, 0606) with its watermark: the readiness log
  position and snapshot. The next check of the same or a later delta commit
  re-evaluates only the entries its commits wrote or retired, the entries whose
  resource, working copy or endpoint `project_branch_readiness_log` shows
  touched since the watermark (statement triggers on entities, relationships,
  relationship contributions and the ledger), and every non-graph entry, with
  the full check's own per-entry checks. Whole-branch checks run again, with
  tombstone dependencies limited to the re-evaluated tombstones. Anything else
  (no stored verdict, a snapshot commit since, a verdict older than 7 days, no
  log triggers, most of the tree touched) runs the full check. A verdict is
  stored when every per-entry check passed; `runs_settled` and
  `archived_entity_overlays`, which every re-check computes again in full, may
  fail. The row is upserted so an older commit's verdict never replaces a
  newer one's.
- **Readiness per commit** (`readiness_refresh`): `finish_commit` asks, after
  its transaction commits, for `refresh_branch_readiness_actor` (queue
  `maintenance`), which runs `stored_branch_checks` for the branch's latest
  commit under a per-branch advisory lock and passes again if a commit landed
  meanwhile. A branch with a stored verdict is re-checked by delta; one without
  (its first commit, or a first commit from before per-commit readiness) gets
  the full check once, there rather than at merge time. A merge after commits
  re-checks only what changed after the last refresh.
- **Plans at production scale.** Every statement reaches the large tables
  through an index from the changes, never by scanning Main: natural keys are
  matched with `=` on columns that cannot be NULL (`key_match`; `IS NOT
  DISTINCT FROM` only for nullable ones, as a filter), since a key spelled
  with it throughout joins by nested loop over the whole table (a
  flip can time out scanning every property value for a registry with no
  targets); moves by target probe the target index once per id
  (`probed_ctids`), because a branch holding most of a table makes the
  planner cost a batch as a sequential scan; ledger moves walk the unsettled
  and resource indexes from a cursor; absent tombstones are one anti-join arm
  per kind. `test_layered_merge_plans.py` explains each batch, flip and
  restore statement on the large tables as it runs, with sequential and
  bitmap scans disabled, and fails on a scan without an index condition.
- **Progress.** The flip and the restore publish after every statement or
  batch under a stage naming the step and table
  (`layered_flip.replaced_foreign.ontology_property_values.entity_id`,
  `layered_restore.labels.entities`), so `progress.stage_timings` shows which
  statement is slow; records count on
  from the run's published total, or readiness and the backfill (which publish
  first) keep every later stage from moving the progress clock.
- **Not yet.** Foreign-lineage eviction reads the branch's edges and units in
  index order.

## Implementation: identity resolution

Resolution inside a branch activates branch-labelled `entity_graph_revisions`
with their `entity_graph_revision_memberships`, and records the head on the
branch's own row (`project_branches.active_entity_graph_revision_id`, 0611);
Main's pointer never names a branch revision. The entity read-model rewrite
of a branch revision writes only branch-labelled entity rows.

`merge_graph_revisions` carries the chain as a fast-forward only:

- **Readiness** (`identity_resolution` check) walks the head's ancestry
  (parent, or the revision a checkpoint restates) to the first revision the
  branch does not own. It must be Main's active revision. When Main resolved
  again after the branch did, the merge is refused with the instruction to
  re-run resolution on the branch; merging either chain would drop the other's
  decisions. A branch-created entity the merge leaves behind that the chain
  merges other entities into also fails the check. Revision numbers are drawn
  across Main and every branch, so promotion never collides on
  `uq_entity_graph_revision_number`.
- **Pre-flip** stage `promote_graph_revisions` relabels the branch's
  memberships to Main in committed batches through the label index. They
  belong to revisions no Main pointer names yet, so Main reads nothing new.
- **Flip** takes the project revision lock, re-checks that Main's active
  revision is the one readiness saw (`GraphRevisionsDiverged` otherwise),
  re-points memberships that name an entity working copy at its Main row,
  deactivates Main's previous revision, relabels the branch's revisions, points
  Main at the head and marks the head's entity rewrite pending from Main's
  previous revision. The next resolution run applies it
  (`complete_pending_read_model`); until then Main's reads resolve through the
  memberships.
- **Restore** step `graph_revisions` relabels the memberships of the branch's
  revisions (still branch-labelled before the flip) back to the branch.

Both tables are `relabel_at_merge`. A merge that predates
this left its revision chain branch-labelled, so Main's pointer resolved to
nothing and needs a repair.

The chain is the outcome; the review behind it is what Main's next resolution
run consults. A settled decision (accepted, or rejected as "not a match") is
terminal for a pair only while the decision and the run that recorded it are
visible (`decisions/terminal_decisions.py`). So after the contracts, the flip
promotes (`merge_resolution_history`):

- every settled branch decision whose endpoints Main can see, with working-copy
  ids re-pointed at Main rows (`ENTITY_REMAP`, built by the shared
  `merge_layered_references.create_remap`), including the two ids inside
  `pair_key` (a key of another shape is kept). Open proposals stay with the
  branch (cycle-owned work). Two branch decisions that name one pair only once
  re-pointed (one keyed by a working copy, one by the logical id) are ranked
  over the whole branch before the first batch
  (`merge_resolution_queue.WINNER_FIRST`): an outcome (accepted, rejected)
  beats `superseded`, a lifecycle marker, whatever their times; otherwise the
  last edit wins, then a protected decision, then the lowest id. The winner is
  protected when any decision of the pair with the same status is. Batching
  cannot change the result. A branch decision
  replaces Main's open proposal for the same pair. A pair Main settled before
  the merge keeps Main's decision: the
  merge never deletes or overrules a settled Main decision, readiness fails
  on a pair settled differently on both sides (`resolution_decision_conflicts`),
  and a conflict that only appears once a working copy is re-pointed is
  counted in the report. Candidates, revision memberships, merge history and
  (after the last batch) the effective-membership cache that named a decision
  left behind are re-pointed at the one on Main;
- the runs those decisions, their candidates and Main's revisions cite, with
  `contract_id` re-pointed at Main's version of the contract (a branch contract
  version stays behind; its policy reached Main as a new version);
- the candidate evidence of promoted decisions, and merge history of promoted
  merges (keeper re-pointed).

All four tables are `relabel_at_merge`. The work runs in batches of settled
decisions (a snapshot of their ids is paged in id order), so no statement grows
with the branch's review; all of it is in the flip transaction, so a failed
merge rolls it back. `backend/scripts/repairs/repair_merged_resolution_decisions.py`
(dry run by default, `--apply`, `--log-file`) applies the same statements in
committed batches to a branch merged before this, holding the project's
revision lock per batch; it logs every decision it plans and the full row of
every Main proposal it replaces. A member promoted before the ranking existed
kept whichever decision of a pair it promoted first;
`backend/scripts/repairs/correct_merged_decision_collisions.py` (dry run by default,
`--apply`, `--log-file`, optional `--repair-log`) gives such a Main row the
branch's winning outcome by the same rule, or only its protection when the
outcomes agree, and never touches a Main decision created before the fork or
after the merge.

### Members merged before their history was promoted

`merged_history.PROMOTED_HISTORY_TABLES` names every table the flip carries
whole-branch: the four resolution tables above, every `ANNOTATION_TABLES`
entry (`merge_annotation_tables.py`) and `agent_engagements`. A member merged
before a table joined that list still holds the table's rows under its label.
`backend/scripts/repairs/repair_merged_branch_history.py --branch-id X [--apply]
[--tables ...] [--batch-size N] [--log-file F]` carries them with the flip's
own code: the resolution repair first, then each annotation table planned once
per asset kind (`merge_annotations.plan_kind`, working copies re-pointed
through the member's and its residual's ledgers) and applied in committed id
windows (`apply_plan`), then engagement plans. The table policies are the
merge's, with one retroactive rule (`merge_annotations.Retroactive`): a Main
row edited after the member joined keeps its key where the table's
`main_edit_wins` is set, since a fresh merge followed by that edit would have
ended with Main's value. Main rows the branch replaces are logged in full;
branch rows a Main row keeps its key against are logged as `main_kept`. It is
a dry run by default (each batch rolled back), refuses a non-member and runs
while a branch run of the project or a compaction of the member is active, and
a re-run is a no-op. The sacred tests of annotations, run history and
resolution review run twice: once through a fresh merge and once through a
merge with both history steps off followed by the repair; Main must read the
same.

Compaction's purge refuses a member whose history the current merge would
still promote (`purge_branch_state` calls `require_promoted`, measured by
running the repair in a savepoint it rolls back; rows a merge leaves behind,
such as annotations of assets Main cannot see, do not count). The worker
pauses the member with `paused: unpromoted history rows remain: <table count,
...>; run backend/scripts/repairs/repair_merged_branch_history.py --branch-id X` and a
critical alert; after the repair an operator queues it again.

## Implementation: compaction

`modules/project_branches/compaction*.py`, run by the Main-only actor
`workers/main_compaction.py` and queued by the `main_compaction_1m` tick (one
live run for the whole database; each run is a slice of at most six hours and
the cursors carry the position).

- **Per table** (every layered table, subject assignments last) a heap pass relabels
  `member -> NULL` (namespace column -> `MAIN_NAMESPACE_ID`) in TID ranges,
  `FOR UPDATE SKIP LOCKED`, at most 5,000 rows per transaction with a 1 s
  `lock_timeout`, cursor in `project_main_compaction_cursors.next_block`. A
  revisit pass through the label index then relabels rows the heap pass
  skipped or that a Main update moved behind the cursor. `updated_at` is not
  written. Lock timeouts retry with backoff; a table still locked after the
  retries ends the slice (`incomplete`) and the next run resumes.
- **Pacing.** A fixed share of IOPS, charged from an estimate of compaction's
  own writes, saturated production's disk in the day: the estimate misses the
  reads a relabel causes, other traffic, and how loaded the disk already is,
  and app queries queued on `DataFileRead` until the app hung. Pacing now has
  two layers (`compaction_pacing.py`):
  - *Ceiling.* `IopsGovernor` charges each batch its estimated random I/O
    (heap tuple plus one entry per index, calibrated so 2,300 IOPS is ~250
    rows/s on entities) and sleeps so the run never averages more than a
    share of `main_compaction_provisioned_iops` (2,300):
    `main_compaction_quiet_iops_share` (50%) inside
    `main_compaction_quiet_hours` (UTC `"HH-HH"`, e.g. `"05-12"`; `"22-06"`
    wraps midnight), `main_compaction_iops_share` (10%) outside it. The
    default is no quiet window, so the 10% ceiling always applies until an
    operator sets one.
  - *Pressure.* Between batches, at most every 2 s, one query on the
    progress pool (not the work session) reads the other active client
    backends, how many wait on I/O (`wait_event_type = 'IO'`), the
    server-wide `blks_read` rate less compaction's own estimated reads, and
    the query's own round trip. A reading at a limit halves the rate and the
    batch size (and the heap span a batch scans); three times a limit drops
    to the floor (2% of the ceiling) and pauses 5 s,
    doubling to 120 s while it lasts, checking cancel and lease every 5 s.
    A quiet reading grows the rate by half, back up to the ceiling; a run
    starts at a quarter of it. A failed reading holds the rate. Batches
    never shrink below 1,000 rows: under pressure compaction waits longer
    between batches rather than paying a commit per few rows. Limits:
    `main_compaction_pressure_io_waiting` (1),
    `main_compaction_pressure_active_queries` (4),
    `main_compaction_pressure_blks_read_per_second` (1,500),
    `main_compaction_pressure_probe_ms` (250). `blks_read` counts reads
    from outside shared buffers, OS-cache hits included, and compaction's
    own reads are only estimated, so it is a proxy; the I/O-wait count is
    the direct signal. The
    reading needs `pg_read_all_stats` (Azure's admin role has it) to see
    other roles' backends.
  - Purge and the post-flip sweep are not paced by pressure: the purge's
    progress callback runs inside its own transactions, so it cannot pause
    there.
- **Triggers** (migration 0603; a compaction transaction sets
  `lodge.main_compaction = on`, transaction-local):
  - `sync_identifier_claim_subject_assignments` no longer fires on
    `project_branch_id`; `trg_identifier_claims_relabel_subject_assignments`
    keeps the per-row rebuild for every other label change (promotion,
    eviction, restore). Compaction relabels a claim batch's derived
    assignments in the same transaction, which gives the same Main
    assignments as the rebuild (`test_main_compaction_triggers.py`).
  - Claim coverage (`bump_resolution_claim_coverage_generation_update`) is
    not bumped: the rows are Main before and after.
  - `lodge_refresh_entity_search_terms_bulk_update` returns at once; search
    terms carry no label, so its work was already a no-op.
  - Foreign-target registry triggers fire only on a non-NULL new label and
    adoption triggers only on INSERT, so a relabel to NULL touches neither.
- **Completion.** Once no Main table holds a row with the member's label,
  and the member holds no history the current merge would promote (else the
  run pauses, see above),
  `purge_branch_state(preserve_history=True, compacted_member=True)` purges
  the member's branch history (it skips the member's Main tables), then the
  member row is set `compacted` under a lock that rechecks every table. The
  row stays as audit. A late row an adoption trigger labelled during the flip
  is relabelled right after it.
- **I2.** A relabel that hits a unique key rolls its batch back, the run ends
  `paused` with the key in `error`, a critical alert is dispatched, and the
  tick skips the member until an operator queues it again.
- **Budget exceeded, not failed.** Every run declares a `max_duration` of six
  hours (`COMPACTION_RUN_KIND`); heavy pacing on a large member can spend the
  whole slice relabelling a small fraction of its rows. Main's
  reads and writes do not depend on compaction, so that is cleanup
  finishing late, not an incident: a run that reaches its deadline having
  relabelled at least one row ends `completed`/`incomplete` -- the same
  outcome a table that stayed locked through its retries already uses --
  instead of `failed`/`deadline_exceeded`, and the `main_compaction_1m` tick
  admits the member's next slice within a minute (no `FAILURE_BACKOFF`: that
  only applies to `failed`). A run that reaches the deadline having
  relabelled nothing is still genuinely stuck and still ends
  `failed`/`deadline_exceeded` with a critical-path alert, so a wedged
  compaction cannot go quiet. The policy
  (`RunKind.deadline_continues_status` /
  `deadline_continues_progress_floor` /
  `deadline_continues_stage`, read through
  `backend.core.runtime.contract.deadline_breach_outcome`) is declared once
  on `COMPACTION_RUN_KIND` and used identically by the recovery sweep and by
  the worker's own cooperative deadline check (`main_compaction._record_failure`),
  so the two paths cannot disagree about the same run. Every other run kind
  leaves this unset and keeps every deadline breach a real failure.
- **Observability.** The run row carries rows relabelled and remaining per
  table, rows/s, ETA, throttle seconds, stage timings and `pacing`: window,
  ceiling and current budget, rate factor, batch size, the last pressure
  reading, samples, pauses, estimated I/O and seconds throttled per reason
  (`ceiling`, `io_waiting`, `active`, `blks_read`, `probe_latency`,
  `no_reading`), written on each stage change and at most every 5 s.
  `MainCompactionCollector` republishes them on `/metrics`
  (`lodge_main_compaction_*`, including `_iops{kind}`, `_batch_rows`,
  `_pressure{signal}` and `_throttled_reason_seconds{reason}`).
- **Measured locally** (native Postgres 18, all production triggers,
  unthrottled): 100K member entities + 100K claims + 100K derived
  assignments relabel at ~9,700 rows/s end to end including purge and flip
  (the local data is cached; production is bound by random I/O). With the
  old trigger path the claims took about the same wall time locally (19.7 s
  against 18.9 s for claims and assignments), but every assignment was
  deleted and reinserted with a new id and claim coverage was bumped 47
  times. Throttled to a 6,900 IOPS budget the run
  held ~850 rows/s with 16.5 s of 17.7 s spent sleeping.

## PR plan

1. Table classification and contract; widen the ownership regex; fix escapes
   (`copy_on_write.py:192`, `merge_resources.py:474,528`,
   `merge_graph_manifest.py:186`, `merge_materializations.py:24-26`,
   `branch_conflicts.py:310`, `branch_scope.py:35,119-153`); equivalence harness
   (golden Main-visible state per table) over the current merge.
2. Fingerprint canonicalization.
3. Entity twin indexes, `main_arms_sql`, EXPLAIN contract tests.
4. Foreign-target registry: generated triggers and backfill.
5. Generated adoption triggers.
6. Layered merge behind `merge_mode='layered'`, with equivalence tests against
   the current merge for every table.
7. Readiness: parity invariant, registry and collision checks; incremental
   storage (P8).
8. Compaction worker.
9. Merge runbook. There is no flag to flip: every merge is layered.
10. D1 (promote facts on Main targets) and retirement of the relabel and
    membership merges; both done.

## Risks

Planner regressions from OR predicates (EXPLAIN tests); raw-SQL writers that
skip the fence or change recording (parity invariant blocks the merge); registry
trigger overhead on large materializations (measured in PR 4); relabel triggers
slow compaction (claims → subject assignments, search terms); derived Main
caches must read members as Main; mapping-keyed children of CoW'd non-graph
resources need equivalence coverage before widening the layered set.
