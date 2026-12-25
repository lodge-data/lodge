# Project branch merge by membership (design, historical)

Status: historical. Approved 2026-09-24; its "Merge" and "After merge" sections
were superseded by `docs/architecture/project-branch-layered-main.md`, and the five-table
membership merge it describes (and the relabel merge before it) is retired:
every merge is now a layered merge. The commit, staging and readiness sections
still describe shipped behaviour. Kept as the record of why merges stopped
rewriting rows.

## Why

A branch tags every row it owns with `project_branch_id`; Main is
`project_branch_id IS NULL`. Merge relabels every promoted row to NULL. Because
the column is indexed, each relabel is a non-HOT update that writes a new heap
tuple and an entry in every index of the table.

The cost shows on a branch that owns most of a project: its
`ontology_property_values` rows (12 indexes), timeseries refs, entities and
tabular contributions all have to be relabelled. On a small managed database a
relabel runs at a few hundred rows/s, faster in heap-page order than in id
order, so one such merge takes days.

The same shape repeats before merge: a commit copies the full cumulative tree
(even for a 2-change commit), staging all changes updates every change
row, and readiness checks and the tree fingerprint walk every entry.

Version-control systems avoid this by sharing structure: a Git merge writes the
changed tree nodes and one commit; Dolt and lakeFS merge in proportion to the
diff. Lodge keeps ordinary Postgres rows, so it gets the same property by
changing how Main decides visibility instead of rewriting rows.

## Model

- `project_main_members(branch_id PK → project_branches ON DELETE RESTRICT,
  project_id, tenant_id, merge_run_id, commit_id, residual_branch_id, state
  ('member'|'compacted'), joined_at, compacted_at)`. A member branch's rows are
  Main.
- `MERGE_IN_PLACE_TABLES` (manifest in `core/project_branches/merge_classes.py`)
  names the tables whose merged rows keep their branch label. Each entry
  declares its promotion target columns, its natural unique keys and any
  derived namespace column (`branch_scope_id`). v1: `ontology_property_values`,
  `entity_timeseries_property_refs`, `entity_tabular_contributions`,
  `tabular_relationship_assertions`, `tabular_relationship_bundles`. Resource
  tables (entities, relationships) are relabelled at merge in v1 because row
  fingerprints include `project_branch_id` (`core/ontology/branch_fingerprint.py`).
- Main visibility for an in-place table is
  `project_branch_id IS NULL OR project_branch_id = ANY(members)`; every other
  table keeps `IS NULL`. The member list is read inside each statement
  (`ARRAY(SELECT ...)`), so one statement never mixes two membership states.

## One visibility helper

`backend/core/ontology/branch_visibility.py` is the only place that writes a
branch predicate:

- `main_owned_sql(alias, table=)`, `scope_owned_sql`, `visible_sql(alias,
  table=, shadow=)` (resource ledger or natural-key shadowing),
  `same_scope_sql(a, b, ...)` for cross-table label equality,
  `exact_branch_sql` for lifecycle code, `scope_params()`;
- ORM twins `main_owned_clause`, `visible_clause`, `scope_owned_clause`;
- `is_main_owned(session, row)` for Python ownership checks.

A contract test (`tests/contracts/access/test_branch_visibility_contract.py`)
rejects hand-written `project_branch_id IS NULL`, `IS NOT DISTINCT FROM
x.project_branch_id`, column equalities, `.is_(None)` on the column and Python
`row.project_branch_id is None` outside the helper, migrations and tests. It
starts with an inventory that may only shrink.

## Merge

Every phase before the flip is resumable and commits in batches.

1. Freeze: status `merging` plus a writer fence (branch-scope transactions take
   `FOR SHARE` on the branch row and refuse a non-active branch; workers check
   before pinning). The flip takes `FOR UPDATE`.
2. Readiness: existing checks, committed with the commit id and a Main
   watermark.
3. Plan (read-only): accepted id work tables; for each in-place table classify
   rows as stay-at-branch (target is a branch-created accepted id), copy-on-write
   (handled at the flip) or residual; probe unique-key collisions with Main.
4. Evict residual rows to a hidden `merge_residual` branch so nothing
   uncommitted becomes Main. Cancel moves them back.
5. Flip (one transaction, O(changes + non-in-place rows)): insert the member row
   first, then today's per-change promotion, deletions, lineage, contracts and
   timeseries replacement; relabel non-in-place rows in heap-page (ctid) order;
   verify; set `merged_at`; commit.
6. After: queue compaction and Main derived-state refresh.

## After merge

- Forks see member rows as Main and copy-on-write them as usual.
- Main edits of member rows happen in place and keep the label. A `BEFORE
  INSERT` trigger per in-place unique key relabels a member row that a Main
  insert would duplicate, so `ON CONFLICT` upserts keep working.
- Purge refuses a member branch; the `RESTRICT` key blocks hard deletes.
- Compaction relabels member rows to NULL in ctid ranges, in short throttled
  transactions, and marks the member `compacted` when none remain.

## Commits, staging and checks

- Delta commits (shipped): a branch's commits form one chain ordered by
  `seq`. Existing commits are `format` 1 full snapshots. New commits are
  `format` 2: they insert one entry per staged change (`commit_seq`) and set
  `superseded_seq` on the parent tree's entry for each changed or excluded
  resource, so a commit, an exclusion and an inline revert cost O(changes).
  An exclusion is only a supersede; no tombstone row is needed. The tree of
  format 2 commit `s` is the branch's last format 1 snapshot
  (`base_commit_id`) minus entries superseded by `s`, plus delta entries with
  `commit_seq <= s` not superseded by `s`. The snapshot is read in place, not
  restamped, because restamping would rewrite the largest trees once at about
  the cost of the copy being removed. `commit_tree` (`commit_tree`,
  `tree_subquery`, `tree_sql`) is the only reader; a contract test rejects
  other access to the entry table. `tree_fingerprint` of a format 2 commit is
  the sum mod 2^256 of `sha256(kind|id|fingerprint)` over the tree, derived
  from the parent's by the delta; the first delta over a snapshot hashes it
  once.
- Stage all and unstage all are one write of the branch row (shipped,
  `modules/project_branches/stage_state.py`, migration 0608). Every write to a
  change draws `change_seq` from `project_branch_change_seq`; stage all
  records a new watermark and `stage_epoch` on `project_branches`. A change is
  staged when it is explicitly staged (`staged`, written only by a selective
  stage), or when its sequence is at or below the watermark, it was not
  explicitly unstaged in the current epoch, and it has an uncommitted current
  version. A later write unstages it by raising its sequence; a revert draws a
  new one too. Unstage all and commit start a new epoch without a watermark
  and clear only the explicitly staged rows. `stage_state` is the only reader
  of the staging columns (`test_branch_stage_state_contract`); a commit seeks
  watermark-staged rows through `ix_project_branch_changes_unsettled`.
  Recording a commit still writes `committed_fingerprint` on each committed
  row, O(staged).
- Readiness is stored per branch and kept current per commit (shipped): every
  commit asks the `refresh_branch_readiness_actor` worker to re-check its delta
  and the changes after the stored watermark, or, for a branch with no stored
  verdict, to run the full check once, in the background. A merge then
  re-checks only what changed after the last refresh (`readiness_store`,
  `readiness_refresh`; see docs/architecture/project-branch-layered-main.md).

## Phases

| Phase | Content |
| --- | --- |
| P1 | Helper module and contract ratchet; migrate call sites by subsystem, in-place tables first. No behaviour change. |
| P2 | Member table, manifest, membership-aware helpers and guards, writer fence, purge refusal, insert triggers. Inactive. |
| P3 | Membership merge behind `merge_mode='in_place'`: readiness split, plan, eviction, flip, retained-source semantics. |
| P4 | Compaction worker with cursors, throttling and metrics. |
| P5 | Remove old helpers; empty the inventory; strict contract. |
| P6 | `commit_tree` helper, delta commits, exclusions by supersede. |
| P7 | O(1) stage all and derived committed state. |
| P8 | Incremental readiness and build/publish commits. |
| P9 | Optional: resource tables join the in-place set after fingerprint v2. |

## Hazards the design must keep closed

- Merge promotes only accepted rows; residual rows must never become Main.
- Retained sources stay `merged`; no writer may reach a member branch.
- NULLS NOT DISTINCT unique keys would otherwise allow a NULL row beside a
  member row with the same key.
- Cross-table joins on `project_branch_id` must use `same_scope_sql`.
- The Main DML guard, flush guard and copy-on-write must treat member rows as
  Main.
- Purge and `ON DELETE CASCADE` must never delete member rows.
- Relabel triggers (identifier claim assignments, entity search terms) are paid
  by compaction and must be measured.
- `promote_referenced_materializations` must see member rows as Main.
- Bundled relationships (`tabular_relationship_bundles`) are not promoted by
  today's merge; confirm and decide their semantics in P3.
