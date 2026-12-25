# Project branches

Lodge has one project runtime model: **Main** and named **Branches**. A branch
is an isolated, persistent overlay for difficult builds across tables, files,
workspaces, pipelines, ontology schema and records, lineage, approvals,
conversations, graph/search projections, embeddings, resolution artifacts,
and run history.

The project header is the only branch selector. Lodge installs the selected
branch on the API client before remounting the complete project workbench, so
every asset list, workspace, query, agent tool, approval, and runtime view
reloads in one context. Checkout first stops the current operator's visible or
hidden agent work in the source branch and waits for the durable run and goal
to become terminal. When an agent creates a branch from Main, the conversation,
durable goal, subsequent tool calls, header selector, API scope, and remounted
workbench move together—the equivalent of `git switch -c`.

In **Branches → Changes**, select a row to inspect it inline. Select it again
to collapse it. If an operation fails, open the failure indicator in the toolbar
for the full report. Press Escape or use Close to return to the list.

Entity resolution merges show on the records they touched. A record merged
away into another reads "Merged into" its survivor, both on its row and in its
details; select the survivor's name to open the survivor's own change. A
survivor reads how many records it absorbed. A survivor you cannot open is not
named. The toolbar states how many records in the view were merged; select it
to list only those, across every page and together with the status filter.
The review API carries the same facts: each entity change has a `merge` object
(`merged_into`, `merged_into_hidden`, `absorbed_count`), the response has
`merged_changes` (null when the count timed out), and `merged=true` keeps only
merged-away records.

## Isolation contract

Branch inspection bounds optional staged/pending status probes to a shared
250 ms query budget. If that budget expires, status is explicitly unknown,
not empty: the page, latest commit and run remain available. Actions remain
worker-validated, and merge checks still run before promotion. Page-query
failures remain visible errors rather than incomplete successful responses.

Check & merge and recoverable branch deletion use an in-page confirmation.
Cancelling sends no operation. A pending confirmation cannot start an operation
after navigation, permission changes, or another job makes the action unavailable.
Merge excludes uncommitted work and retains the source branch for inspection.

**Resolve changes** replays selected committed edits against Main in a cancellable
background job. The selection is pinned to the reviewed branch commit and limited
to 20,000 distinct change IDs. Compatible fields merge automatically; ambiguous
fields and missing branch-point evidence remain unchanged unless an operator
supplies an explicit per-change choice. Each explicit choice includes the reviewed
Main fingerprint, so a changed Main record requires a new review. Created resources
without a Main identity and staged or modified work are rejected by this operation.

The advanced selection accepts `change-id branch|main Main-fingerprint`, followed
by optional field choices such as `field:/to_entity_id=main` or
`field:/properties/source_observations=branch`. Field choices select values from
the existing reviewed records; they cannot supply invented values. Paths use JSON
pointer escaping (`~1` for slash, `~0` for tilde); percent-encode whitespace and
delimiter characters in the text input. Paths are case-sensitive. At most 100
non-overlapping paths can be selected per change. Identity and project/tenant
scope are protected, arrays are selected whole, and nested paths require object
parents on both sides. Selecting a key absent on one side explicitly removes it;
a key absent on both sides is rejected. Deleted resources cannot use field choices.
The worker also checks that the branch payload still matches its committed
fingerprint before applying these choices. Each field decision is recorded in the
resolution audit and change ledger; no implicit union of evidence arrays occurs.

Rebase updates working copies and their change ledger atomically, preserving Main
and every existing commit. Cancellation or a lost execution lease rolls back the
entire selection. Review the complete downloadable resolution audit, resolve any
remaining differences, then stage and commit the rebased edits before merging.
Inline agent rebases are limited to 1,000 selected edits; larger selections use
the same worker-backed control surface rather than an unbounded tool call.

Main rows have no branch identifier. A branch read may inherit Main inputs and
adds only its own copy-on-write overlay; Main never sees branch rows, and sibling
branches never see one another. Collection queries and direct-by-ID lookups use
the same rule. A URL copied from one branch returns not found in Main or a
sibling.

Branch-owned runtime records include approvals, operations,
snapshots, lineage, pipeline runs, resolution runs,
candidates, checkpoints, graph facts, and progress. The central storage guard
fails closed when code attempts to update or delete a Main or sibling row from
a branch, even if a handler omitted a scope predicate. Bulk SQL and background
workers have the same enforced boundary.

Lineage traversal includes the provenance of inherited Main inputs. A table
inherited from Main therefore still traces back to its connector inside a
branch. These reads explicitly constrain both tenant and the Main/selected-branch
overlay; sibling-branch edges remain invisible. Lineage writes and cleanup
continue to require exact branch ownership.

Notifications belong to their recipient, not the selected branch. The inbox,
unread badge, and read actions cover that recipient's in-app deliveries across
checkouts, including historical branch-stamped deliveries. Source events retain
their branch provenance; inbox event details are joined only through the
recipient's delivery with matching tenant scope. Marking a notification read
does not modify its event, another person's inbox, or email/Slack delivery logs.
**Mark all read** uses the newest displayed delivery as its cutoff, so newer
notifications remain unread. Read status is refreshed from the server after a
save; failed saves remain visible instead of temporarily clearing the badge.

Conversations are another exception: the transcript belongs to the user and
survives branch retirement. Checkout binds its active tool/runtime context to
the selected branch; merge or delete rehomes it to Main and closes stale
branch-owned workspace tabs. Merge then cleans up promoted branch state;
delete preserves it for restoration.

Every project-owned database table must carry a branch namespace or appear in
the reviewed Main-only control-plane manifest. Every queued actor must be
declared Main-only, carry an explicit `project_branch_id`, discover one exact
branch from a control record, or be a branch lifecycle actor. Adding an
unclassified table, queue consumer, cross-branch lookup, or external-storage
mutation fails the sacred contracts.

Immutable blob, Parquet, and table bytes may be content-addressed and physically
shared, like Git objects, but every readable reference is branch-owned.
Destructive object-store and warehouse operations prove exact ownership before
the first side effect. Mutable derived state—including pgvector records,
OpenSearch documents, approval queues, run streams, cancellation flags, locks,
WOPI state, presence, and governed egress grants—uses the branch namespace in
its key or query.

Entity and type embeddings, resolution checkpoints, scoring artifacts, remote
ANN indexes, projection jobs, and retry leases remain branch-specific. A retry
restores its original branch and resumes persisted work rather than rebuilding
or overwriting another branch.

Only Main originates unattended schedules, polling connectors, and automatic
triggers. A branch retains those definitions as data, but they run there only
when an operator or agent explicitly starts them. Explicit runs have the same
tools, project credentials, approvals, operations, and governed side-effect
rules as Main.

## Writing to a Main-owned resource from a branch

The write guard refuses any mutation of a Main-owned row while a branch is
checked out. Copy-on-write is the way through, and it is **opt-in**: the call
site asks for the branch's copy, the guard never forks anything on its own.

After an ORM flush, the guard writes its collected change markers in batches of
at most 1,000 rows within the same transaction. Each resource retains its final
state for that flush. Conflicts update the current fingerprint, clear staging
state, and preserve the original and committed fingerprints. Change details are
merged rather than replaced, so the branch point copy-on-write recorded at the
fork (`base_fingerprint` and `base_snapshot`) survives every later write to the
working copy; without it the divergence check cannot tell a moved Main from an
untouched one and rebase has nothing to replay against. Every fork, including
datatable and workflow-automation working copies, records both keys through
`fork_point_details`; a contract test fails if any other code writes them.
The fork's Main fingerprint is also kept in `before_fingerprint`, which is set
once and never moved by later writes. A savepoint or
transaction rollback restores the resource changes and their audit markers
together. Explicitly recorded markers keep their existing suppression rules.
Conversation-plane rows are never recorded: a conversation notes where work
happened, is not branch content, and is never promoted.

**Fork at the first point the row's id is consumed, not at the first write.**

That is the whole rule, and it is stricter than it looks. A fork gives the
branch a *new row with a new id*. Anything that captured the old id before the
fork keeps pointing at Main: a service constructed with `workspace_id=str(row.id)`,
a realtime fence keyed on it, a provenance target already stamped, a blob
written under it, an allocated physical table name. Those consumers cannot be
rebound afterwards, which is also why the flush guard must not fork
automatically -- by the time `before_flush` runs, the id is already out in the
world. It refuses instead, and the refusal is the feature.

A branch write has exactly three legal outcomes. Choose deliberately:

- **Fork** -- the normal case. `ensure_working_copy` returns the branch's copy;
  it is a no-op on Main and idempotent inside a branch, so it is safe to call
  unconditionally on a write path.
- **Tombstone** -- deletes. A branch may not physically remove a Main row, so
  the deletion is recorded as a branch change that merge replays. See
  `record_branch_deletion`.
- **Refuse, with an actionable message** -- when copy-on-write has no honest
  answer. A DataTable's `pg_table_name` is globally allocated, so a generic
  fork would collide; `restore_datatable_metadata` refuses and says why. A
  refusal that names the next move is a better product than a fork that
  corrupts something quietly.

Resolving an id follows from the same fact. Because a working copy has a new
id, an operator-supplied id must go through `visible_scoped_row_or_none`, which
follows the logical-id link recorded at fork time. A plain `session.get` misses
the copy and reports "not found" for a resource that plainly exists.

An entity read by id (`GET /ontology/entities/{id}`, and every caller of
`resolve_entity_refs`) follows the link in both directions. The selected scope
answers Main's id, or any branch's working-copy id, with its own version of
the record: the branch's copy, or Main's row when the branch never forked it.
An entity of the project that the scope has no version of (created on another
branch) answers 404 with code `entity_not_on_branch`, never a bare "not found".
The record page moves its tab to the id it was answered with, so a tab opened
on Main, or before the branch forked the record, keeps working after a branch
switch.

Document, file, and table metadata reads also resolve Main and working-copy
IDs to the selected branch's version. Their pages update the URL to that
version. A branch-only asset is not visible on Main or a sibling branch.
This ID resolution applies to reads; it does not redirect writes to another
version. Document consent remains enforced for the logical document and the
requested and selected versions.

### Using a Main model deployment from a branch

A branch may run inference against a ready Main model deployment of the same
project, as it reads any other Main asset, as long as the branch is not being
deleted and has not taken a branch copy of that deployment's model. A resolution contract or operation
type on the branch can therefore select a Main M2 encoder or M3 scorer, and the
signed delegation it mints names the branch. The rule is
`serving_intents.deployment_usable` in Python and
`lodge_private.model_serving_branch_inherits` in the serving receiver
(`lodge_model_serving_intent`), whose signed proof carries the caller's branch.

- Each inference request, with its stored input, output and access evidence,
  belongs to the branch that made it. Main and other branches cannot read it.
- Idempotency keys are per scope (`deployment_id, project_branch_id,
  idempotency_key`), so a branch never replays or collides with Main's request.
- Policy quotas and the monthly budget count requests and deployments on
  every branch, in admission and in the capacity read. The deployment's cost
  meter moves by an atomic increment for every caller. The request's own cost
  stays on the branch's row.
- Deploying a Main model or stopping a Main deployment from a branch is
  refused with `deployment_owned_by_another_scope` (409). Any other write to a
  Main deployment row from a branch is refused by the branch-scope flush guard.
  A branch-owned deployment stays unusable from Main and from other branches.

`backend/tests/contracts/access/test_branch_copy_on_write_contract.py` holds a
shrinking inventory of mutation sites that do not yet fork. It backstops
mutations only: it cannot see deletes, and it cannot see a fork that happens
*after* the id was consumed. The rule above is what covers those.

## Git-style changes and merge

Every durable branch asset or workspace write appears in one changes view:

- **Untracked** or **modified** changes remain only on the branch.
- **Staged** changes are selected for the next commit.
- **Committed** changes form the immutable tree eligible for merge.

Branches that add authored ontology types, operation types, or app changes also
run structural overlap checks against Main:

- **`parallel_relationship_types`** flags new branch relationship types that
  share `(from_entity_type, to_entity_type)` endpoints with existing Main
  relationship types (including cross-project links).
- **`overlapping_operation_types`** flags new branch operation types on the
  same target entity type whose `effect_schema` writes the same created entity
  types, relationship types, or exact target property set as an existing Main
  operation.
- **`branch_sample_entities`** is an informational warning when an authored
  branch also introduces a small number of manually created records without
  source provenance (such as scratch test records).

When `parallel_relationship_types` or `overlapping_operation_types` finds an
overlap, **Check & merge** refuses the merge until the operator either chooses
**Reconcile on branch** (handing the exact findings to the branch agent to
reuse Main's canonical definitions and combine net-new work) or explicitly
acknowledges the overlap (`acknowledge_overlaps: true` on `merge-runs` and
`merge`).

An entity resolution merge is not a state of its own. A record merged away
keeps its change and state, and the review marks it with its survivor (see
**Branches → Changes** above).

Like git, a merge carries commits only. While any change is uncommitted it is
refused (`all_changes_committed`, checked when the merge is requested and again
in readiness) unless the request names exactly how many it leaves out:
`leave_uncommitted` on `merge-runs` and `merge`, and on the agent's merge. A
different count is refused. The refusal is a 409 whose detail is
`{"code": "uncommitted_changes", "message": ..., "uncommitted": N}`; Check &
merge answers it with a second confirmation naming N. One commit takes every
staged change whatever its size: the API commits inline up to 10,000 staged
changes and hands a larger staging to the background commit run (202 with the
run), never refusing it or asking for parts. A new commit's response reports
`uncommitted_after`, the changes it did not include, such as one edited after
it was staged. A merge's report states `left_out`: the changes it left on the
branch.

Every kind merge can promote is change-tracked: assets, and the kinds the
write guard derives from the same registry merge uses (`NAMED_MODELS`), such
as entity and relationship types, glossary terms, reports, operation types,
agent tasks, functions, operational rules, site model versions and the project
ontology schema. Creating, editing or deleting one in a branch records a
change without the service having to. Merge brings along what a promoted
resource needs on Main even when it was not staged: the functions a workflow's
nodes run, the action a rule proposes, and a site model's source file,
geometry, frame transforms with their reviews, and projection runs.

Branches merged before glossary terms, reports and operation types were
tracked can hold such rows, still labelled with the branch and hidden from
Main. `python -m backend.scripts.repairs.repair_hidden_branch_rows` lists them per
merged branch (a read-only dry run); `--apply` promotes them as a committed
creation would be, and leaves any whose name Main has since taken. Site model and model versions,
together with model card revisions, are numbered after Main's existing
versions in branch order. Model training runs move with their model, but
releases and deployments stay in the branch. Canonical property definitions
are project vocabulary created on first use, not staged resources. Every
definition the branch created merges. If Main defined the same name after the
fork, Main's definition absorbs the branch's aliases, value aliases and enum
values, and Main's own value type and conflicting value aliases win.

An edited Main resource (a copy-on-write working copy) lands in the Main row,
whose id never changes (`merge_resources`, `merge_datatables`). A DataTable
also keeps its `pg_table_name` and its `storage_format`: the working copy holds
its own name until the branch is purged, and a working copy is created in its
Main table's engine, whatever new tables use. When both are native, the
branch's transactions and files move to the Main row (Main's live files end at
the branch's first snapshot), and table branch pointers or checkouts Main
already has by name or user take the branch's head. When either is Iceberg, the
branch's rows are committed to Main's table as a new version. Every Iceberg
commit, a merge's included, puts the catalog pointer back if its transaction
rolls back, so a failed merge leaves Main's table exactly as before.
`test_layered_merge_cow_kinds.py` edits one Main row of every non-graph kind and
pins the resulting Main.

A mapping attached to a table's branch working copy cannot be merged safely:
the copy's identity differs from the Main table and its materialization history
still names the copy. The merge refuses a commit containing such a mapping.
Leave that mapping out, merge the intended changes, then approve a replacement
mapping on the Main table and verify its output before using it.

There is no Final, Working, Ignore, proposal, or hidden exclusion state. The
operator or agent reviews diffs, stages only clean deliverables, writes a commit
message, and merges the latest commit. Later edits become modified or untracked
again and do not alter the committed tree. A pipeline definition and its
Pipeline workspace are one resource, so they create one diff and one
merge action.

Large commits freeze the complete tree and update the staged ledger in one
transaction. Snapshot copies seek through the tree's resource keys in batches
of at most 1,000 entries, including inherited entries when only a few changes
are staged. Batch key selection limits the inherited and staged inputs before
combining them. The snapshot INSERT uses that same bounded selection, avoiding
repeated full-tree scans or sorts in either key selection or payload copying.
Copies and ledger updates check cancellation and publish progress
between batches; failure rolls back both the snapshot and ledger so
the staged selection remains available for retry. Statement and lock timeouts
remain enforced for each batch.

To remove reviewed changes from the merge selection, use **Exclude changes**.
Select committed change IDs, provide a reason, review the selection, and confirm.
The background job pins the reviewed commit and creates an audited successor;
it never changes the original commit or deletes source resources. Selections
are limited to 20,000 distinct IDs and must have no staged or newer edits.
Retained entries are streamed and copied in cancellable batches within one
transaction. Cancellation or failure leaves the original selection intact.
Copy batches seek through the immutable parent and apply only the exclusions
within that batch; they do not repeatedly query the complete exclusion list.
Progress counts records examined, including excluded records. When an atomic
commit, exclusion, or rebase retries, lifecycle work counters include work from
earlier attempts while the operation counter describes the current attempt.
Repeated counters alone do not refresh the progress clock.
Planned deployments may hand off staging and unstaging, whose completed batches
are durable. Atomic commit, exclusion, rebase, and promotion work holds the
normal deployment drain instead: restarting it would replay its unfinished
transaction. Unexpected process shutdowns still preserve the original data and
return the run for a fenced retry.
The operation's downloadable audit report records the exact excluded changes
and both commit IDs. Excluded changes become untracked or modified and can be
staged again deliberately. Large trees cannot use synchronous agent reverts;
use this background operation instead.

Mixed commits, including copy-on-write graph edits, are checked in bounded
1,000-entry batches using the commit's indexed resource order. Name and Main-base
lookups are grouped by resource kind. Name checks load only IDs and names, not
complete resource properties or provenance payloads. Exact Main entity-name checks use a
project/name index limited to active Main rows; they retain case-sensitive
equality and do not normalize names or impose uniqueness. The index is built
concurrently with retry-safe recovery of interrupted builds. Endpoint and
deletion dependencies are checked against the complete commit, not only the
current batch. Workers publish
check progress and honor cancellation between batches; full conflict records
remain available for review.

Relationships are skipped as already in Main only when all durable content
matches, including properties, evidence, review state, and valid-time bounds.
Copy identifiers and creation/update timestamps do not affect equality, and
working-copy endpoints resolve to their Main identities. Different observations
with the same endpoints and relationship type remain distinct records. A
relationship may reference an uncommitted entity working copy without promoting
that entity's edits; merge resolves the reference to the existing Main entity.
Readiness still refuses the merge until that working copy is committed or
discarded.

The archived working-copy check obtains its complete count and up to five
examples in one database query, avoiding a second scan of the same branch data.

Stable-ID graph deletions whose targets are already absent from Main are no-ops.
Merge holds their IDs in an indexed transaction-local database workset, rather
than loading them or emitting a promotion operation for each absent record.
Existing Main targets and copy-on-write deletions still follow normal checks and
promotion. The merge report's `skipped_already_absent` manifest is lossless: its
complete set is the immutable commit's stable-ID entity/relationship deletions
minus the complete `except_entry_ids` list. `count` gives the skipped total;
`commit_id` identifies the retained source needed to reconstruct every record.
The exception list is not truncated. The manifest commits atomically with the
merge, and its meaning does not depend on Main's later state.

Readiness requires a commit, every change committed, settled branch runs (stopped model deployments included: a branch
deployment is purged with the branch and would otherwise keep serving, and billing, untracked), provenance on
committed graph facts, committed relationship endpoints in Main or the same commit, valid structured tables, no
operation type or resolution contract naming a model deployment made on the branch (`serving_citations`), and no
conflicting Main content. A queued or failed background projection is visible, cancellable where long-running, and
cannot remain silently queued without worker dispatch.

The `schema_type_content` readiness check compares each committed entity or relationship type's recorded content
fingerprint with its current branch definition. A definition changed after review, or an older commit that predates
content fingerprints, must be reviewed and saved again, then staged and committed before merge. This prevents a later
schema edit from silently entering an earlier commit.

Committed deletions still undergo worktree, Main-divergence, and deletion-dependency checks. They do not promote live
content, so their former rows need not retain live-output provenance, populated table schemas, or available Main
names. Created and updated resources retain all live-content checks.

Links from a branch into another project are checked again on the owner's Main. `foreign_link_targets` refuses the
merge while a link points at a record the owner has since deleted or archived: remove the link or have the owner
restore it. A target the owner merged into another entity passes. `foreign_inbound_links` lists deleted entities that
other projects link to, which are archived with a tombstone, not removed. Deprecating or deleting an entity type other
projects use needs `acknowledge_dependents` on the merge request.

Relationship provenance can be stored inline or in an active, accepted, asserted source contribution attached to that
exact relationship in the same tenant, project, and branch. Both bounded and set-based merge checks recognize these
contributions; rejected, negated, stale, or cross-scope assertions do not satisfy readiness. JSON null is not source
evidence.

`main_has_not_diverged` fails when Main changed a resource after the branch forked it. Rebase replays the branch's
edit onto current Main field by field: fields only Main changed are adopted, fields only the branch changed are kept,
and a field both sides changed differently is reported as a conflict instead of being picked silently. An edit whose
branch point snapshot was not recorded is recovered from current Main while Main still hashes to the fingerprint taken
at the fork; once Main has moved it is refused. Either case is settled by rebasing again with a resolution per change
(`keep: branch` or `keep: main`), which decides only the contested fields and is recorded on the change. Rebased
resources are unstaged and must be staged and committed again before merge.

`identity_resolution` fails when the branch's identity resolution no longer builds on Main's current revision: Main
resolved again after the branch did, or a repair on the branch rebuilt its graph without a parent. A merge carries the
branch's resolution only as a fast-forward, so neither side's merges are dropped. Rebase resolution (in the branch
review, or `POST /api/admin/pipelines/branches/{branch_id}/resolution-rebase`, MCP `rebase_branch_resolution`) queues a
resolution run that starts a new branch revision from Main's active revision and replays the accepted decisions the
branch's head holds and Main's does not. Main keeps every merge it has, the branch keeps its own and its repairs, and
the branch then merges as a fast-forward. Poll `GET /api/admin/entity-resolution-runs/{run_id}`. The rebase refuses,
changing nothing, when one of the branch's merges is ruled distinct on Main (settle it on Main or repair it on the
branch first) or when the rebuilt graph would not hold every replayed merge; it answers 409 when the branch already
builds on Main's revision.

`discard_uncommitted` removes never-committed entity, relationship, and
operation-run working copies. An entity goes together with the branch
relationships and operation runs that point at it (an operation run holds its
target through a RESTRICT foreign key): the refusal lists their change ids and
says which are committed and must be reverted first, and selecting them with
the entity removes all of them in one call.

Merge and delete are worker-backed jobs with persisted status, operator-readable
progress, errors, and cooperative cancellation. Merge promotes only the latest
commit, and every merge takes one path (docs/architecture/project-branch-layered-main.md):
the branch joins Main by membership, so the entities, relationships and graph
facts it created become Main without being rewritten. Before that, rows the
merge does not accept (skipped duplicates and every copy-on-write working
copy, plus the uncommitted work merges left behind before they refused it)
move to a hidden residual branch in resumable batches. One transaction (the flip) then applies copy-on-write edits to their
stable Main rows, deletes tombstoned Main rows, replaces time-series
publications, promotes the other committed resources one by one, re-points
lineage to stable Main identities and records a compact commit/merge audit.
Background compaction later folds the member's rows into base Main and only
then purges the branch's history; nothing waits for it. No merge relabels a
graph row (`test_no_relabel_merge_contract.py`). Merges run on PostgreSQL
only.

API keys start a merge through `POST /api/admin/pipelines/branches/{branch_id}/merge`
(`backend/api/managed_pipelines/project_branch_merge.py`), which calls the same
`enqueue_branch_run(action="merge")` and dispatches the same worker as the UI's
Check & merge; there is no second merge path. Every API-key merge, on that
route or on `merge-runs`, first needs the key's `merge:branches` scope
(`require_branch_merge_permission`), then `branch.write` on the exact branch
inside the key's project allowlist and tenant. `expected_commit_id` is compared
under the branch lock, a retry joins the active run or returns the succeeded
one, and the key is stored as `report.requested_via` and copied into the
merge's `branch_merge` provenance metadata and `asset.branch_merged` payloads
(`requested_via_audit`). Only an interactive administrator can grant the scope
(`backend/api/api_keys/tenancy.py`), and each grant or removal writes an
`api_key.scopes_changed` event.

The agent's `control_project_branch` merge is held to the same grant for work
a key started. API-key authentication puts the key in an ambient origin
(`backend/core/auth/api_key_origin.py`), which listeners fold into
`origin_api_key_ids` on conversations, agent tasks, pipelines (definitions,
versions, steps, triggers), operation types, operational rules, pipeline runs
and operation runs (`register_api_key_origin`: on insert and on content-column
edits only). Pipeline and operation runs also fold in the origin of what they
execute when created, so a schedule or rule firing later keeps it. Chat turns, agent-task dispatch and operation agent invocations then run
under their conversation's recorded keys, so nested work inherits them. The
merge refuses unless every key in that chain holds `merge:branches`, read live
(`backend/modules/api_keys/merge_grant.py`), and records the chain in
`report.requested_via`.

Every project role can review a branch, so the review never shows more than the
project's live record rules allow. Each change is shown only when the reader may
open the record it changes (the same governed check opening the record uses).
Hidden changes are counted as "+N hidden" and never named: lists, commit trees,
change details, staging responses and the agent's branch tool all skip them, a
lookup of a hidden change answers "branch change not found", and staging or
discarding "all matching" a search touches only visible changes. Under a name
search the hidden count is omitted, because it would reveal that a hidden name
matched. Merge run reports, conflicts, check details and leftover examples name
records, so they are withheld from a reader who cannot open every changed record.
A reader cleared for the whole project, with no rule still being applied and no
hold, sees everything without a per-change check. Branch metadata (name, status,
commit messages, counts) stays visible to every role.

The branch catalog remains readable while a branch operation holds the selected
branch, so reloading the control page can recover its progress and cancel controls.
Project access and branch-read permissions still apply; ordinary writes remain blocked.

The batches before the flip commit and check cancellation between them. A
cancelled or failed merge hands the branch back row for row, in committed
batches, before its run becomes terminal.

Delete is recoverable. It hides the branch, returns conversations to Main, and
closes stale branch tabs while preserving the complete branch worktree, commits,
workspace revisions, snapshots, files, lineage, and runtime history. Deleted
branches remain listed under **Deleted** and can be restored by exact branch ID.
Deleting a branch with commits or uncommitted changes requires an explicit
confirmation; an agent may
only delete after the operator explicitly requests it. Restore fails safely if
another active branch has claimed the same name.

An API key with `write:branches` can start this job with
`DELETE /api/admin/pipelines/branches/{branch_id}`. The response is a branch
run; a key with `read:projects` can poll
`GET /api/admin/pipelines/branch-runs/{run_id}` for progress, or use
`POST /api/admin/pipelines/branch-runs/{run_id}/cancel` to request cancellation.
Deletion of committed or uncommitted work returns `409` unless the operator
has authorized it and the request sets `confirm_committed=true`. The key's
project allowlist and the caller's branch permissions still apply.

Only an active branch takes data writes. Every write transaction to a branch,
from a request, worker, pipeline or agent, reads the branch's status
`FOR KEY SHARE` once (`backend/core/ontology/branch_write_fence.py`); a branch
run's `FOR UPDATE` waits for those transactions, and once the run has set the
status, new writes are refused until it ends. A write can no longer land
between a merge's snapshot and its flip and become Main uncommitted.

### Leftovers of a merge

What a merge leaves out is never deleted. Uncommitted ledger and graph rows
move to the merge's residual branch. Uncommitted per-change resources (tables,
mappings, workspaces, files and their children) keep the merged branch's label,
beside history annotation promotion still carries to Main. Before the member's
compaction purges what is left, it requires that history to be promoted, then
moves every remaining labelled per-change row to the residual
(`merge_leftovers.park_member_leftovers`). Merges made before uncommitted work
was refused lost such rows to that purge.

A merged branch's change review reports `merge_leftovers` (the uncommitted
changes and examples) and the Changes pane shows them with **Recover as a
branch**. `POST /api/admin/pipelines/branches/{branch_id}/recover-leftovers`
(MCP `recover_branch_leftovers`, agent `control_project_branch` action
`recover_leftovers`) turns the residual into an active branch named
`<branch> (recovered)`. It brings over the per-change rows of the resources the
residual's ledger names, with the rows that reference them; rows keep their
ids, ledger and history. Graph rows the merge discarded (working copies whose
committed edit reached Main, duplicates of Main facts) and their facts move to a
new hidden residual, and recovered rows that named a committed working copy are
re-pointed at its Main row. The recovered branch is then committed, checked and
merged like any other. Recovering twice, or a merge that left nothing
uncommitted, is refused.

A leftover change whose rows no longer exist anywhere (removed before the merge
without updating the ledger) cannot be recovered. Its ledger row moves to the
same hidden residual, nothing is deleted, and the recovery reports how many
such changes it set aside (`unrecoverable_changes`, with examples). When every
leftover change is unrecoverable, no branch is reopened.

Recovery moves every leftover row in one transaction, which on a large merge
outlasts a request, so it runs in the background. The route answers 202 with a
`recover_leftovers` branch run; poll `GET /branch-runs/{run_id}`. Its report
names the recovered branch (`recovered_branch_id`, `recovered_branch_name`)
and counts `recovered_changes` and `unrecoverable_changes`. A retry while the
run is active returns it, and a retry after it succeeded returns the finished
run with 200. The merged branch keeps its status throughout; the run publishes
progress after every statement and can be cancelled, which rolls everything
back. In the Changes pane, **Recover as a branch** shows the run's progress and
then offers the recovered branch.

A table that a branch created is skipped as already in Main only when Main holds
a table with the same name and identical content. Main keeps one table per
content, so a differently named table with identical content blocks the merge
(`content_in_main`, naming Main's table) until it is renamed, changed or
dropped; it is never dropped silently.

The flip and the merge report commit together, and the branch keeps its rows
as a Main member rather than being purged. If a worker stops after the flip,
the retried run finds the durable merge marker (`merged_at`) and returns the
recorded report; it never replays Main writes.

The agent follows the same discipline: create or enter a branch, build and run
there, inspect the diff, stage only clean assets and workspaces, commit, resolve
every failed readiness check, and merge only when end-to-end delivery was
requested. A succeeded merge run is completion evidence; a draft, sample,
queued job, or self-authored verification file is not.

### Run stage metrics

Every background branch run (stage, unstage, commit, revert, rebase, merge,
delete) records where its time went in `progress.stage_timings` on its
`project_branch_merge_runs` row, written with the progress update each batch
already makes. Wall time and database statement time since the previous
progress publish are attributed to the stage being published; cancel checks
(`checkpoint`), the progress writes themselves (`progress_write`) and the time
after the last publish (`after_last_progress`) are separate stages. Totals
carry over when a run is reclaimed. The API's `/metrics` republishes active
runs and the 50 most recent terminal runs of the last 24 hours as
`lodge_branch_run_stage_{seconds,db_seconds,db_calls,db_max_seconds,publishes,records}{run,action,stage}`,
`lodge_branch_run_records_done{run,action,stage}` and
`lodge_branch_run_timestamp_seconds{run,action,status,kind}`.

## Release gate

Any change to branches, merge, or the Main read paths ships only with
`make test-branch-sacred` green. The suite (`backend/tests/acceptance/branches`,
pytest marker `sacred`) holds one principle: **after a merge, Main reads what
the branch showed**, through the same HTTP endpoints the app calls, and ingest
on Main afterwards behaves as if the data had always been on Main. It runs in
about a minute on a laptop and in CI's `Branch Merge Sacred Gate` job on
every backend change; the PR gate treats a skipped job as a failed one.
`scripts/agent-test-plan.py` and `lodge impact` name it for branch, ontology,
Library, lineage, table and file paths.

The scenario is a season rebuild for a sports project: Main has a Teams
table and mapping; a branch creates a time-series Players mapping over Main's
native Box scores table, whose `plays_for` relationships are bundled; writes
physical relationships; edits a Main team (copy-on-write); creates a datatable,
archives another, uploads two files (archiving one) and records lineage; and
commits and merges through the worker path. It is read as the branch before
the merge and as Main after it, and the two views must be equal:

| Surface | Endpoints |
|---|---|
| Entity detail (properties, relationships and total, facets, merged members) | `GET /api/ontology/entities/{id}` |
| Relationships, physical and from bundles (`branch_scope_id`) | `GET /api/ontology/entities/{id}/relationships` |
| Time series and timeline | `/timeseries`, `/timeseries/{property}`, `/timeline` |
| Lineage | `GET /api/assets/{kind}/{id}/lineage` |
| Library: counts, kind and type facets, name search, updated-ordered pages | `GET /api/projects/{id}/workspace`, `/api/ontology/entities/facets`, `/api/ontology/entities/page` |
| Datatables (archived included) and files | `GET /api/tables`, `/api/tables/{id}`, `/api/projects/{id}/files/{id}` |

The comparison drops only what a merge legitimately changes
(`backend/modules/project_branches/merge_views.py` lists each case): owner labels, a working copy's id (mapped to its Main row), request
timings, and the times of a row a copy-on-write edit lands in, which the flip
stamps with the merge's time. The suite also checks:

- **References.** No Main-visible row in any table names an entity or
  relationship id Main cannot see. Columns are discovered from the database
  catalog (foreign keys, every `uuid`/`uuid[]` column named `*entity_id(s)` or
  `*relationship_id(s)`, caches included, and polymorphic `*_kind`/`*_id`
  pairs), so a new column is covered when it is added
  (`backend/modules/project_branches/main_references.py`). Historical survivor
  elections can name branch-only or deleted records; live effective membership
  references are checked separately.
- **Identity resolution and copy-on-write.** Variants resolve duplicates with a
  graph revision made on the branch, point bundles at a working copy, and
  resolve a duplicate into an entity the branch edited (before and after the
  edit). A branch reads a working copy's merged-record and mention totals by
  the copy's id and its Main row's, as Main does after the merge.
- **Editor state and annotations.** A spreadsheet open in Main's realtime
  editor and edited on the branch opens on Main with the merged content, and
  the pre-merge editor session is refused; a branch avatar upload does not
  change the picture Main serves, and after the merge Main serves the branch's
  pictures (a Main table's and a branch-created table's).
- **Annotations.** Notes, custom field values, tags, pins, bookmarks (one by a
  working copy's id), an agent conversation's context asset, a document
  workspace attachment and an engagement plan made on the branch read the
  same on Main; the engagement's merge gate is cleared by the merge. A branch
  edits Main's note or field value in its own row, and cannot delete Main's.
- **Run, evidence and review history.** A pipeline, connector and
  transform the branch created keep their run history, sync jobs and usage;
  a verification run keeps its disposition, transition, world snapshot and
  coverage; a rejected graph fact keeps suppressing it; a parked extraction
  item stays in review; the effective projection policy is the branch's.
- **Resolution review.** Decisions a reviewer settled on the branch (a
  protected and an unprotected "not a match") list, count and read the same on
  Main, and Main's next resolution run treats the protected pair as settled.
- **Library freshness.** "Last materialized" and staleness on Main equal the
  branch's: the merge carries the promoted assets' materialization events and
  records none of its own.
- **Ingest after the merge.** On the merged mapping and on a control built on
  Main: an unchanged source reuses the last run, a changed source runs
  incrementally from it, and no entity, contribution, bundle or time-series
  source is duplicated.
- **Zero members.** With no merged branch, Main answers exactly as before
  layered Main, and reads no more rows than the plain `IS NULL` form.

A check the suite expects to fail names its open bug with
`known_bug(reason)` (strict: the check passing fails the gate until the entry
is removed) or `xfail(strict=True)`. Nothing in it may skip: the suite's conftest fails a skipped
test, and a fixture error under an xfail mark, and
`backend/tests/contracts/architecture/test_branch_sacred_gate_contract.py`
fails if the marker, the Make target, the CI job or the strictness goes away.
When a merge or read path changes what Main shows, extend the scenario and the
surfaces here rather than adding a one-off test elsewhere.

### Post-merge verification

Every real merge runs the suite's comparison on a sample of its own data
(`backend/modules/project_branches/merge_verification*.py`), because the
synthetic scenario cannot cover every shape a customer branch has:

1. After readiness and before the pre-flip batches (which rewrite the branch),
   it samples up to 200 entities deterministically from the commit (keyset
   seeks from a pivot hashed from the commit id): copy-on-write edits, dedup
   canonicals (revision memberships, merge history), entities with bundled
   relationships and with time series, then any committed entity; plus 20
   committed datatables and files. It reads them as the branch: listed in the
   Library or not, detail (name, type, aliases, properties, mention and
   merged-record totals), merged member names, the relationship window with
   its total, time-series properties, a name search (first 50), and the
   Library's counts per asset kind and entity type.
2. After the flip commits it reads the same sample as Main, normalizes both
   sides with `merge_views.Normalizer`, diffs them, and runs the reference
   invariant scoped to the commit's working copies (up to 5,000) and the
   sample, each statement under a 2 s timeout.
3. It records `report.verification` on the merge run: `status`
   (`verified`, `differences`, `error`, `interrupted`, `pending`), the sample by
   reason, per-surface compared/difference counts, every difference line,
   reference problems and skipped columns, rows left on the residual branch,
   and seconds per phase. The run API adds a typed `verification` summary and
   the Changes pane shows "Merge verified" or "Merge differences found".

Differences never undo a merge. The run still succeeds with stage
`completed_with_differences`; the worker logs the differences at ERROR, and
`/metrics` exports `lodge_branch_merge_verification_differences{run,status}` and
`lodge_branch_merge_verification_seconds{run,phase}` for alerting. Both reads
use their own read session, never the merge's transaction, so they take none
of the flip's locks. The branch read happens before Main sees the merge and is
capped at 20 s (the Main read at 30 s, references at 20 s); on the season
scenario each read takes about 0.2 s. A run resumed after its pre-flip batches
cannot read the branch any more and records `interrupted`.

## Pipeline tests

Pipeline tests are saved fixtures and assertions executed by the normal
pipeline runtime on the checked-out branch. They are not a separate
simulation lane and do not create another project context. Their runs, outputs,
lineage, approvals, and cancellation state are ordinary branch-owned records.
Tests do not bypass connectors, credentials, operations, or outbound approval
policy.

## Collaborative visibility

`GET /branches` enriches each branch with batched, access-filtered collaboration
metadata (`branch_catalog_summary.py`): author (`created_by_name`), latest
activity timestamp (`last_activity_at`), grouped change counts
(`change_counts`, `total_changes`, `uncommitted_changes`, `commit_count`),
active merge/rebase runs (`active_run_action`), active branch agent goals
(`active_agent_count`), caller-visible authored resources touched by the branch
(`touched_resources`, filtered through `ChangeAccess`), and peer branches
editing the same visible resource (`overlapping_branch_names`).

- The **Branches** page and project-header branch switcher display author,
  relative activity, live agent/run state, grouped change scope, and sibling
  branch overlaps at a glance, and support `/projects/{projectId}/branches?branch={branchId}`
  deep-linking.
- App workbenches, Ontology Studio, and workspace info/hub pages show a compact
  in-context **branches editing** indicator whenever another active branch
  modifies that resource, linking directly to branch review.
- Published apps on Main flag **Unpublished** directly on the builder toolbar
  whenever the saved app revision is ahead of the live public release (including
  after a branch merge promotes updated app code).

## Operator workflow

1. Select or create a branch in the project header.
2. Build, run, and inspect normally; the branch indicator stays visible.
3. Open **Branches → Changes** to review the dirty tree and diffs.
4. Stage only the clean assets and workspaces intended for Main.
5. Commit with a concrete message and resolve every readiness failure.
6. Merge the commit to Main and watch persisted progress, or cancel safely.
7. Checkout Main; Lodge stops any remaining operator-owned agent work first.
8. Move a branch to **Deleted** when none of its committed work should reach
   Main; restore it from the same view if the work is needed again.
