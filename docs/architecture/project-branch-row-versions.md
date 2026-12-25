# Project branch row versions (design)

Status: P1 shipped; P2–P5 shelved (see "Decision"). Extends `docs/architecture/project-branch-layered-main.md`. It covers only entities and relationships. Every other copy-on-write kind keeps today's copy-on-write (see "Scope").

## Decision

The P0 measurements (section 12) did not meet the gate in section 16:

- M8: almost no sampled relationship copy differs from Main only in its
  endpoints, so the neighbourhood cascade is far below the 25% bar.
- M11: edited entities have a low degree (median zero).
- M5: most edits are relationship copies, and per M8 almost none of the relationship copies are endpoint-only forks.
- M13 could not be read without `pg_stat_statements`, and no reader shows ledger mapping as a material cost.

P1 (version-local columns) shipped as part of the copy-on-write fix for every
non-graph kind. P2–P5 (about 5–7 engineer-weeks and 45 FK swaps) are
not worth their migration risk for background minutes. Revisit if a workload
shows endpoint-only forks at a material share, or if ledger mapping shows up in
read profiles.

## 1. Why

Copy-on-write gives a branch's edit of a Main row a new physical id. That one fact causes most of the remaining per-branch cost:

- **Facts follow the copy.** Property values, provenance, claims, embeddings, profiles, contributions, geo positions and lineage all attach to the working-copy id. Before the flip, the layered merge has to re-point them (`merge_layered_batches.py:340-410`, `rebase_working_copy_facts`). On a branch with many edits that is about half of the pre-flip work. The flip then re-points endpoints and lineage again (`merge_layered_flip.py:134-227`, `_plan_remaps` and `_remap_to_main_rows`).
- **Editing an entity forks its whole neighbourhood.** `ensure_branch_entity` (`modules/ontology/operations/object_state.py:31-90`) copies every visible adjacent relationship so it can point at the new entity id. A single edit of a high-degree entity writes N relationship copies, N ledger rows, N commit entries and N readiness checks. These are edits nobody made.
- **Readers translate between working and logical ids:**
  - `visible_scoped_row_or_none` (`core/ontology/branch_scope.py:169-210`, 108 call sites)
  - `branch_resource_overlay_predicate_sql` (`core/ontology/branch_scope_sql.py:44-76`, 61 sites)
  - `canonical_branch_entity_sql` (`read_models/branch_entity_identity.py`, 7 sites)
  - `logical_resource_ids_for_branch` (`copy_on_write.py:295-329`, 6 sites)
  - the `entity_remap` temp tables (`merge.py:270-301`, `merge_graph_bulk.py:36,183-211,378-390`, `merge_layered_recheck.py:41`)
  - the materialization preload (`tabular_mapping/materialization/existing_entities.py:95-137`)
  - the readiness endpoint coalesces (`branch_checks_bulk_graph.py:253-268`, `branch_checks_bulk_support.py:110-112`)
- **"Is this row created or edited" is inferred from `resource_id <> logical_resource_id`.** About 26 sites use it (`models/project_branches.py:40` `WORKING_COPY_SQL`, `merge.py:241,279`, `merge_graph_bulk.py:57`, `branch_conflicts.py:355,373`, `discard.py:128`, `rebase.py:142`, `merge_layered_flip.py:254,285-303`, and others).
- **Unique columns collide between the copy and the original at merge.** A DataTable merge failed with `data_tables_pg_table_name_key`. The cause is at `merge_resources.py:214-218`: the generic column copy writes the working copy's `pg_table_name` onto the Main row. An autoflush inside `_merge_datatable_storage` then fires before line 236 restores the original name.

## 2. The idea

A branch's edit of a Main row is a second physical row with the **same `id`**. It is distinguished by an immutable `version_owner`:

| row | `id` | `version_owner` | `project_branch_id` (label) |
|---|---|---|---|
| Main row | L | `ORIGIN` (uuid 0) | NULL or a member |
| Branch-created row | X | `ORIGIN` | B |
| Branch B's edit of L | L | B | B |

- Everything that references an entity or relationship (facts, endpoints, lineage, URLs, operation targets) references the logical id L. Nothing is re-pointed at any time.
- The label (`project_branch_id`) still decides visibility, exactly as today. Version rows carry label B, so they flow through the existing predicates unchanged.
- `version_owner` exists only for identity: uniqueness, the ORM primary key, and foreign keys. Labels move (eviction, membership, compaction), so they cannot be part of identity. `version_owner` never moves after the row is written.

The fact tables already work this way. `ontology_property_values` rows are keyed `(entity_id, property_name)` per label, and the branch row shadows Main's (`modules/ontology/property_values/scope.py:21-72`). This design extends the same rule to the two resource tables that facts hang from.

## 3. Options considered

| Option | Readers | FKs | Migration | Verdict |
|---|---|---|---|---|
| **A. In-table versions, PK `(id, version_owner)`, `version_owner NOT NULL DEFAULT ORIGIN`** | Unchanged. The label plus ledger shadow already picks the branch row. | Re-pointed to `(id, graph_origin)` using a constant column | Metadata-only column adds, one concurrent unique index, 45 FK swaps, 2 PK swaps. No table rewrite. | **Chosen** |
| B. Surrogate row id plus `logical_id` column on the same table | Every join on L (`JOIN entities e ON e.id = pv.entity_id`) misses the version row. Readers must project and join on `COALESCE(logical_id, id)`, which is today's mapping moved elsewhere. ORM `.id` is still the physical id, so writers leak it into facts. | Unchanged | Cheap | Rejected: keeps the translation layer |
| C. Side table `entity_branch_versions` (SQL:2011 current/history split) | About 570 read sites (145 `select(Entity)`, 53 `select(EntityRelationship)`, 301 raw `FROM/JOIN entities`, 72 raw relationship reads) would have to read a UNION of both tables | Unchanged | Cheap | Rejected: reader migration is roughly 5x larger than A |
| D. PostgreSQL inheritance (`versions INHERITS entities`) | Free: a parent scan includes the child | Parent only | Cheap | Rejected: `UPDATE/DELETE entities WHERE id = L` without `ONLY` also hits the branch version, and the ORM flush cannot emit `ONLY`. That breaks isolation. |
| E. Composite PK using the label `(id, project_branch_id)` | Unchanged | FK columns would follow label changes, so compaction would cascade into every fact | Needs NULL in the PK, which the ORM cannot UPDATE (it renders `= NULL`) | Rejected |
| F. List partitioning by owner | Unchanged | FK to a partitioned PK needs the partition key in referencing tables | Table rewrite | Rejected |
| G. Keep copy-on-write, re-point facts lazily (alias table plus compaction) | Main reads by L miss facts still on R until compaction, so Main hot reads would need an alias join. That breaks I5 and adds planner risk. | Unchanged | Cheap | Rejected |
| H. Keep copy-on-write but write facts and endpoints on L | ORM `.id` is R, so every writer must translate R to L. That is the same bug class. The relationship cascade stays. | Unchanged | Cheap | Rejected as a half-step |

**FK mechanics in A.** A foreign key must reference a unique key, and `id` alone stops being unique. Each of the 32 referencing tables gets one column, `graph_origin uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000'`. Adding a column with a constant default is metadata-only in PG11+ and does not rewrite the table. Each FK becomes `(entity_id, graph_origin) REFERENCES entities (id, version_owner)`. One `graph_origin` column serves every FK in its table: for example, `ontology_property_values.entity_id` and `.relationship_id` share it.

This keeps the current semantics:
- Facts always reference the origin row.
- `ON DELETE CASCADE` fires when the origin is deleted, as today.
- Deleting a version row (a branch discarding its edit) cascades nothing. The branch's facts on L stay valid, which is the correct behaviour.
- The 12 `SET NULL` FKs use `ON DELETE SET NULL (entity_id)` with a column list, which needs PG15+ (measurement M1).

The fallback, if a constant column is unacceptable, is an identity table `graph_identities(id PK)` with single-column FKs. It costs a backfill of every entity plus the relationship count, and one insert per new entity through a trigger.

## 4. Model

- `entities.version_owner`, `entity_relationships.version_owner`: `uuid NOT NULL DEFAULT ORIGIN`. Also `CHECK (version_owner = ORIGIN OR version_owner = project_branch_id)`, added `NOT VALID` and validated later.
- PK `(id, version_owner)` on both tables. The ORM declares both columns `primary_key=True`.
- `graph_origin` on the 32 FK-source tables (inventory in M3) and on `entity_relationships`, for its endpoints.
- `ORIGIN = MAIN_NAMESPACE_ID` (`core/project_branches/merge_classes.py:261`). Add `version_owner` and `graph_origin` to `IDENTITY_COLUMNS` (`core/ontology/branch_fingerprint.py:35`). A version row then fingerprints exactly like the content it copies, and stored fingerprints stay valid (I4).
- Ledger: a change for a version row has `resource_id = logical_resource_id = L`. The discriminator "this change edits a Main row" becomes explicit, defined once as `MAIN_EDIT_SQL` in `models/project_branches.py`, replacing `WORKING_COPY_SQL`, plus a Python twin `edits_main(change)`. Implementation:
  - If M7 shows every legacy working copy has `before_fingerprint`, use `(resource_id <> logical_resource_id OR before_fingerprint IS NOT NULL)`. `fork_point_details` is already the only writer of the base keys (`docs/project-branches.md:135-137`, contract-tested).
  - Otherwise add `forks_main boolean NOT NULL DEFAULT false` (metadata-only).
  - `ix_project_branch_changes_working_copies` is rebuilt concurrently on the new predicate.

**Invariants** (added to I1–I6 of the layered design):

- **V1.** At most one row per `(id, version_owner)`. Only a version row has `version_owner <> ORIGIN`, and then it equals its label.
- **V2.** A Main-visible row always has `version_owner = ORIGIN`. Version rows are never labelled with a member: the flip applies them and deletes them before inserting the member row.
- **V3.** Every reference to a graph row is a logical id and carries `graph_origin = ORIGIN`.
- **V4.** A branch has a version of L only if it has a ledger row `(branch, kind, logical = L)` that edits Main. That ledger row is the shadow the read predicate uses.

## 5. Visibility with layered Main

- **Main** = base ∪ members. The existing predicate is unchanged. Version rows are labelled with a non-member branch (V2), so Main never sees them. No `DISTINCT ON` or superseded marker is needed on Main paths. The Main-only partial indexes (`ix_entities_main_active_*`) and the member twins (0598) are untouched.
- **Branch B** = `label = B OR (main_owned AND NOT EXISTS ledger(B, kind, logical = row.id))`. This is today's `branch_resource_overlay_predicate_sql` and `branch_scope_clause`. The version row matches the first arm and the Main origin is hidden by the second. "Top layer wins per logical id" is exactly this shadow, and it already exists.
- **Siblings** do not see B's version (its label is B).
- **Resolving a caller's id** is `id = L` plus the scope predicate, which returns exactly one row. The ledger lookup in `visible_scoped_row_or_none` becomes an identity mapping for version-mode branches (it finds `resource_id = L`, then selects `id = L AND label = B`), so it keeps working unchanged. It is deleted in P5.
- **Facts** are keyed on L. Branch rows shadow Main's by natural key (`visible_sql(shadow=)`, `visible_property_sql`).
- **Tables read with non-shadowing overlays**: `entity_identifier_claims` (`blocking.py:463`, `set_based.py:102`), `entity_embeddings` (`postgres_ann.py:78,112`, `remote_ann.py:228,287`). They now see the union of Main's and the branch's rows on L. Today they see the branch rows on R and Main rows on a hidden L. P4 settles each one with the equivalence harness.
- **Superseded-marker alternative (rejected)**: making the member's version Main by marking the origin superseded would add a predicate to every Main read and rebuild the partial indexes. Deleting the origin instead would cascade Main's facts. Applying the version into the origin row costs O(edits) and leaves Main reads as they are.

## 6. Write path (version-mode branches)

- `ensure_working_copy` (`copy_on_write.py:27-98`) and `ensure_working_copies` (`copy_on_write_bulk.py:22-120`):
  - Lock the origin as today (lines 63-74).
  - Insert `type(row)(id=row.id, version_owner=B, project_branch_id=B, **content)`.
  - Record the ledger with `resource_id = logical = L` and `fork_point_details`.
  - `_clone_geo_position` (227-258) is no longer needed, because geo is keyed on L.
- `ensure_branch_entity` (`object_state.py:31-90`): the adjacent-relationship cascade is removed. Endpoints still name L, which is still correct.
- `record_branch_deletion` (`copy_on_write.py:169-224`) works unchanged: `row.id` is L. Deleting a version row cascades nothing.
- `record_working_copy_change` (261-292) works unchanged.
- The flush guard (`branch_scope.py:404-461`) and the assignment guard (342-388) are unchanged: a version row is labelled with the scope. The ORM UPDATE `WHERE id=:id AND version_owner=:vo` cannot touch Main's row.
- Fact writers need no change. `entity.id` is already L. This is the main payoff.
- `discard_uncommitted` (`discard.py:128`): discarding an edit deletes the version row only. Relationships pointing at L no longer have to be discarded with it.

## 7. Merge, rebase, readiness, compaction, ledger

- **Merge (layered, flip).** For committed edits, `apply_graph_edits` (`merge_layered_recheck.py:94`) keeps its set-based UPDATE of origin content from the version row. The join is spelled `v.id = o.id AND v.version_owner = :branch AND o.version_owner = ORIGIN`, with the same `age(xmin)` recheck. The version rows are then DELETEd in the same transaction, before `join_main`. A delete is only an xmax set with no index writes, so it is cheaper than today's eviction UPDATE on a table with 23 indexes.
  - Uncommitted versions are still evicted to the residual branch before the flip. Their label and `version_owner` both move, and nothing references version rows. Restore reverses this.
- **What merge no longer does:**
  - the `rebase` stage (`merge_layered_batches.py:340-410`, and `STAGES` in `merge_layered_plan.py:64`)
  - `_plan_remaps` and `_remap_to_main_rows` (`merge_layered_flip.py:134-227`), which already filter `resource_id <> logical_resource_id` at line 166 and become no-ops
  - relationship endpoint mapping in `_merge_working_copy` (`merge_resources.py:193-197`, 247-)
  - `logical_resource_ids_for_branch`
- **Facts on L:**
  - `delete_replaced_main_rows` (`merge_layered_main_rows.py:52-110`) still deletes Main twins in unique-keyed tables. This is the same cost as today, now without the rebase in front of it.
  - Branch facts on L now register in the foreign-target registry, because the target is Main-owned. `evict_registry_facts` (`merge_layered_batches.py:62-103`) must exclude targets that have a committed Main edit. Those facts are promoted, which matches today's "facts on committed working copies promote" and keeps equivalence. D1 later removes the distinction altogether.
- **Rebase** (`rebase.py:116-265`):
  - Main side = `(L, ORIGIN)`, branch side = `(L, B)`, base = ledger `base_snapshot`. `load_rebase_resources` (227-265) loads both by L.
  - The field-level three-way merge, the conflicts and the `keep:` resolutions are unchanged. Only the lookup is simpler.
- **Readiness:**
  - Endpoint checks lose their coalesces (`branch_checks_bulk_graph.py:253-268`, `branch_checks_bulk_support.py:110-112`), because endpoints are already Main ids or ids in the same commit.
  - `ledger_parity` still holds, since version rows are labelled and have ledger rows.
  - New checks for V1 and V2, plus **orphaned versions**: a version whose origin is gone.
  - A Main hard delete of L after the fork is reported as today's `main_has_not_diverged` failure. Rebase `keep: branch` re-inserts `(L, ORIGIN)` from the version, which is possible because the id is free.
- **Compaction** is unchanged, since version rows never carry a member label. `compaction_member.py` completion asserts that no row has `version_owner = member`.
- **Commit tree and fingerprints**: entries keyed `(kind, L)`. Tree fingerprints for new branches hash L instead of R. No format change.
- **Ledger**: the 4.6M legacy rows stay as they are. Version-mode changes simply have `resource_id = logical`. Everything that reads "created" as `resource_id = logical_resource_id` (for example `merge_graph_bulk.py:57`, `merge.py:241`, `branch_checks_bulk_graph.py:75`, `branch_checks_bulk_support.py:60`, `branch_conflicts.py:373`, `merge_layered_flip.py:254`) moves to `NOT edits_main(...)`.

## 8. Hot reads and plans

| Read | Main | Branch |
|---|---|---|
| Entity page, count, name | Unchanged predicate and indexes | Unchanged. Version rows are in `ix_entities_branch_active_*`. Fewer branch rows overall, because no relationship cascade. |
| By id | `session.get(Entity, (L, ORIGIN))`. The PK `(id, version_owner)` leads with id. | `id = L` + scope predicate: a PK prefix scan plus the ledger `overlay_lookup` probe, as today |
| Relationship traversal | Unchanged | `from_entity_id = L` reaches Main and branch edges directly. No `canonical_branch_entity_sql` joins, no forked copies. |
| Property values by entity | Unchanged | Unchanged predicate. No R/L union for edited entities. |

Add to `test_layered_merge_plans.py`: the apply-and-delete flip statements, and PK-prefix plans for `id = L`. Add a Main EXPLAIN contract proving that no Main read plan changes, because the predicates do not change.

## 9. Online migration (no rewrites, resumable)

Each step is its own migration or stage. Each uses the `lock_timeout` and "wait out long transactions" pattern of 0605/0606, so none of them queues behind a long-running materialization.

1. `ADD COLUMN version_owner ... DEFAULT ORIGIN NOT NULL` on the two graph tables, and `graph_origin` on the 32 FK-source tables. Metadata-only. 34 brief `ACCESS EXCLUSIVE` locks, each retried.
2. `CREATE UNIQUE INDEX CONCURRENTLY uq_entities_id_version ON entities (id, version_owner)`, and the same for relationships. A heap scan of both tables. Minutes on a large database.
3. For each of the 45 FKs, in its own transaction: `ADD CONSTRAINT ..._v FOREIGN KEY (col, graph_origin) REFERENCES entities (id, version_owner) ON DELETE <same> NOT VALID` (brief `SHARE ROW EXCLUSIVE` on both tables), then `DROP CONSTRAINT <old>`.
   - `NOT VALID` constraints are enforced for every new write and cascade as usual.
   - Validation is implied by the old valid FK and the constant default, so `VALIDATE` is optional. If run, schedule it off-peak: it takes `SHARE UPDATE EXCLUSIVE` and scans the table (property values is the largest).
   - Progress is in a cursor table, so the stage resumes at the next FK.
4. `ALTER TABLE entities DROP CONSTRAINT entities_pkey, ADD CONSTRAINT entities_pkey PRIMARY KEY USING INDEX uq_entities_id_version`, and the same for relationships. Brief `ACCESS EXCLUSIVE` with no data movement.
5. Ledger: add `forks_main` if M7 requires it. `CREATE INDEX CONCURRENTLY` the new working-copies index, then drop the old one.
6. `ADD CONSTRAINT ... CHECK (...) NOT VALID` for V1, validated in the background.

Nothing is backfilled: existing rows read the `ORIGIN` default. Rollback is the reverse order until the first version row exists. After that, the flag in P4 is the kill switch, and version-mode branches must merge or be discarded before any rollback.

## 10. Compatibility layer and dual mode

- `project_branches.row_versions boolean NOT NULL DEFAULT false`. It is set at creation when `settings.branch_row_versions` is on. Legacy branches keep new-id copy-on-write until they merge or are deleted, or until the optional P5 converter runs.
- For a version-mode branch, every legacy mapping degrades to an identity mapping: ledger `resource = logical`, so `logical_resource_ids_for_branch` returns `{}`, `_plan_remaps` skips, and `working_copy_batch` finds nothing to rebase. Mixed operation therefore needs no second read path. Only the ~26 "created vs edited" discriminators must switch to `edits_main` first (P3).
- A version-mode branch requires `merge_mode='layered'`. The per-change path (`merge_resources.py:160-240`) would work, since it already filters by label, but the test matrix stays smaller.
- New sacred contracts (`tests/contracts/access/test_branch_row_versions_contract.py`):
  - `session.get` on a versioned model outside the helper fails. The composite PK already makes it fail loudly at runtime.
  - An `include_all_project_branches` select or raw DML on `entities` or `entity_relationships` must constrain the label or `version_owner` (inventory of about 142 option uses and about 33 raw DML sites; the list may only shrink).
  - No `resource_id <> logical_resource_id` or `WORKING_COPY_SQL` outside `models/project_branches.py`.
  - Non-shadowing overlays on versioned or fact tables must be allowlisted with a reason.

## 11. Unique columns

Versioning does not remove unique collisions on its own. A version row sits beside its origin in the same table. Physical allocations (`pg_table_name`, blob keys, Iceberg locations) are **version-local columns**. They are declared per model (`__version_local_columns__`), never copied by apply or merge, and excluded from three-way merge alongside `UNMERGEABLE_COLUMNS`. Entities and relationships have no unique columns besides the PK (catalog-verified), so v1 needs none. The DataTable failure is fixed in P1 by skipping these columns in the copy loop at `merge_resources.py:214-218`. That fix does not depend on versioning.

## 12. Measurements (read-only)

The probe, run against a database that holds a large branch:

```python
from backend.config import settings
from sqlalchemy import create_engine, text
e = create_engine(settings.database_url.replace('+asyncpg', ''))
B = '<branch id>'
G = "('entities'::regclass,'entity_relationships'::regclass)"
def prep(c):
    c.execute(text("SET TRANSACTION READ ONLY")); c.execute(text("SET LOCAL statement_timeout='120s'"))
def q(c, label, sql, **p):
    try:
        for r in c.execute(text(sql), p).all(): print(label, tuple(r), flush=True)
    except Exception as ex:
        print(label, "ERR", str(ex)[:200]); c.rollback(); prep(c)
with e.connect() as c:
    prep(c)
    q(c, "M1", "SHOW server_version")  # >= 15 for SET NULL (col)
    q(c, "M2", "SELECT 'pub', pubname FROM pg_publication UNION ALL SELECT slot_type, slot_name FROM pg_replication_slots")
    q(c, "M3", f"SELECT confrelid::regclass, conrelid::regclass, confdeltype, convalidated FROM pg_constraint WHERE contype='f' AND confrelid IN {G} ORDER BY 1,2")
    q(c, "M4", f"""SELECT c.relname, c.reltuples::bigint, pg_relation_size(c.oid)>>20 AS heap_mb,
        (SELECT count(*) FROM pg_index i WHERE i.indrelid=c.oid) AS idx FROM pg_class c
        WHERE c.oid IN (SELECT conrelid FROM pg_constraint WHERE contype='f' AND confrelid IN {G})
           OR c.oid IN {G} OR c.relname='project_branch_changes' ORDER BY 3 DESC""")
    q(c, "M5", """SELECT resource_kind, count(*) FROM project_branch_changes WHERE branch_id=:b
        AND resource_id<>logical_resource_id AND change_type<>'deleted' GROUP BY 1""", b=B)
    q(c, "M6", """SELECT ch.branch_id, br.status, count(*) FROM project_branches br JOIN project_branch_changes ch
        ON ch.branch_id=br.id AND ch.resource_id<>ch.logical_resource_id
        WHERE br.archived_at IS NULL AND br.status IN ('active','merging') GROUP BY 1,2 ORDER BY 3 DESC LIMIT 25""")
    q(c, "M7", """SELECT count(*) FILTER (WHERE before_fingerprint IS NULL), count(*) FROM project_branch_changes ch
        JOIN project_branches br ON br.id=ch.branch_id AND br.archived_at IS NULL
        WHERE ch.resource_id<>ch.logical_resource_id""")
    # M8: share of relationship copies that differ from Main only in endpoints (the cascade)
    q(c, "M8", """SELECT count(*) FILTER (WHERE w.relationship_type=m.relationship_type AND w.properties=m.properties
          AND w.review_status=m.review_status AND w.valid_from IS NOT DISTINCT FROM m.valid_from
          AND w.valid_to IS NOT DISTINCT FROM m.valid_to
          AND (w.from_entity_id<>m.from_entity_id OR w.to_entity_id<>m.to_entity_id)) AS endpoint_only, count(*)
        FROM (SELECT resource_id, logical_resource_id FROM project_branch_changes WHERE branch_id=:b
              AND resource_kind='relationship' AND resource_id<>logical_resource_id AND change_type<>'deleted'
              ORDER BY resource_id LIMIT 20000) ch
        JOIN entity_relationships w ON w.id=ch.resource_id JOIN entity_relationships m ON m.id=ch.logical_resource_id""", b=B)
    # M9/M10: facts per edited entity and their Main twins (sample of 5,000 edits)
    S = """(SELECT resource_id, logical_resource_id FROM project_branch_changes WHERE branch_id=:b AND resource_kind='entity'
            AND resource_id<>logical_resource_id AND change_type<>'deleted' ORDER BY resource_id LIMIT 5000)"""
    for t in ("ontology_property_values", "entity_identifier_claims", "ontology_property_provenance",
              "entity_embeddings", "entity_profiles", "entity_document_contributions"):
        q(c, "M9 " + t, f"SELECT count(*) FROM {S} s JOIN {t} f ON f.entity_id=s.resource_id", b=B)
    q(c, "M10", f"""SELECT count(*) FROM {S} s JOIN ontology_property_values f ON f.entity_id=s.resource_id
        JOIN ontology_property_values m ON m.entity_id=s.logical_resource_id AND m.property_name=f.property_name
        AND m.project_branch_id IS NULL""", b=B)
    # M11: degree of edited entities = relationship forks per entity edit
    q(c, "M11", f"""SELECT percentile_disc(ARRAY[0.5,0.9,0.99]) WITHIN GROUP (ORDER BY d), max(d) FROM (
        SELECT (SELECT count(*) FROM entity_relationships r WHERE r.from_entity_id=s.logical_resource_id)
             + (SELECT count(*) FROM entity_relationships r WHERE r.to_entity_id=s.logical_resource_id) d FROM {S} s) x""", b=B)
    q(c, "M12", "SELECT relname, n_tup_ins, n_tup_upd, n_tup_del, n_tup_hot_upd FROM pg_stat_user_tables WHERE relname IN ('entities','entity_relationships')")
    q(c, "M13", "SELECT round(total_exec_time)::bigint, calls, left(query,120) FROM pg_stat_statements WHERE query ILIKE '%project_branch_changes%' ORDER BY total_exec_time DESC LIMIT 15")
    q(c, "M14", "SELECT pid, now()-xact_start, state, left(query,80) FROM pg_stat_activity WHERE xact_start < now()-interval '10 min'")
```

What each result decides:

- M1: whether the `SET NULL (col)` form is available.
- M2: `REPLICA IDENTITY` handling.
- M3/M4: the FK swap order and the size of each lock window.
- M5/M8/M11: the cascade share of the branch's edits, which is the decision gate below.
- M6: the legacy population P5 must drain.
- M7: `before_fingerprint` versus a new `forks_main` column.
- M9/M10: rebase rows saved, and twin deletes that remain.
- M12: the Main hard-delete rate, which is the orphan-version risk.
- M13: the time readers spend in ledger mapping.
- M14: the lock windows for step 9.3.

## 13. Phases (each can ship on its own)

| Phase | Content | Size |
|---|---|---|
| P0 | Section 12 measurements and the decision gate | 0.5 d |
| P1 | Version-local columns declaration. Fix `merge_resources.py:214-236` (the `pg_table_name` copy). Regression test from the repro. | 1 d |
| P2a | ORM composite PK. `get_graph_row` helper. Migrate the 103 `session.get(Entity/EntityRelationship, …)` sites. Contracts. No DB change is needed: the ORM PK is only an ORM-side declaration. | 3–4 d |
| P2b | Migrations 9.1–9.6 with the resumable FK-swap stage and a runbook. Add `version_owner` and `graph_origin` to `IDENTITY_COLUMNS`. Inactive: no version rows exist yet. | 4–5 d + prod window |
| P3 | `MAIN_EDIT_SQL` / `edits_main` replaces `WORKING_COPY_SQL` and the ~26 comparisons. DML and include-all contracts. Allowlist the non-shadowing overlays. | 3–4 d |
| P4 | `row_versions` flag. Version writes in `copy_on_write.py` and `copy_on_write_bulk.py`. Drop the cascade in `object_state.py:47-90` for version-mode branches. Flip apply and delete (`merge_layered_recheck.py:94`, `merge_layered_flip.py:285-303`). Registry eviction rule. Rebase load. Discard. Readiness V1/V2/orphan checks. Equivalence harness: legacy vs version mode give identical Main-visible state; the cascade and intermediate ids differ by design. Update `docs/project-branches.md:60-64,144-172` and the layered doc. | 8–10 d |
| P5 | Once M6 shows no live legacy working copies (or after an optional resumable converter, about 3 d): delete the rebase stage and restore steps, `_plan_remaps` and `_remap_to_main_rows`, `canonical_branch_entity_sql`, `logical_resource_ids_for_branch`, the `entity_remap` tables, the `existing_entities.py` mapping, the ledger lookup in `visible_scoped_row_or_none`, `branch_entity_identity.py`, and the identity CTEs in `entity_branch_scope.py`. About 1,000–1,500 lines removed. | 4–5 d |
| P6 (optional) | Other copy-on-write kinds (datatable, document, types, automations), only if measured. They are O(changes) `relabel_at_merge` today. | — |

Total P0–P5: about 5–7 engineer-weeks.

## 14. Comparison with other systems

- **Dolt**: rows are identified by primary key within each branch's tree. An edit is a new value under the same key, and merge is a three-way diff by key. Foreign keys are checked per branch, and merge reports violations instead of re-pointing anything. Lodge gets the same effect with facts keyed on L and orphan or divergence checks at readiness.
- **lakeFS**: the path is the identity. A branch's staged object shadows the committed one at the same path, and deletes are staged tombstones. This is Lodge's ledger shadow plus tombstone ledger rows, which stay unchanged.
- **Neon**: page versions are layered per timeline, and a read resolves "the newest version at or below my LSN on my timeline or its ancestor". GC and compaction fold layers in the background. That corresponds to layered Main plus compaction. Row versions add the per-key resolution inside a branch, which layered Main already provides for facts.
- **SQL:2011 temporal tables** (SQL Server, DB2) keep a current table and a history table with the same PK, and FKs reference the current table only (option C). **MariaDB system versioning** keeps history in the same table and silently adds `row_end` to the PK, with a sentinel value for current rows. That is option A's `version_owner = ORIGIN` sentinel.
- **Oracle Workspace Manager** adds a version column to the PK of `<table>_LT`, resolves workspaces through views and enforces referential integrity with triggers. It shows what happens if resolution is put on every read. A avoids that because the label predicate already resolves versions.

## 15. Risks

- **FK and PK swaps on hot tables.** 45 brief lock acquisitions compete with long materializations. Mitigation: `lock_timeout` retries, a cursor stage, and an M14-guided window. Validation is optional.
- **Code that selects by id alone across branches.** Once versions exist it gets two rows. Mitigation: the include-all/DML contract, and the composite PK makes `session.get` fail loudly.
- **A Main hard delete of an origin with a live version** cascades the branch's facts on L. This is already true today for facts on untouched Main rows. It is reported as divergence; rebase `keep: branch` restores the origin row, but not the cascaded facts. M12 sizes it. If it turns out not to be rare, add a `BEFORE DELETE` trigger that refuses deleting an origin whose versions sit in active branches, for non-merge callers.
- **Behaviour change**: a branch URL for an edited entity now also resolves in Main, to Main's version. Branch-created ids still return not found in Main.
- **Non-shadowing fact readers** now see Main's and the branch's facts on the same L. They must be settled by equivalence before P4 ships.

## 16. Is it worth it? Recommendation

- **Merge time alone does not justify it.** The time it saves is pre-flip background work that is invisible to Main and can be cancelled.
- **The design does pay off by removing three things:**
  1. The relationship cascade: every entity edit forks its whole neighbourhood, inflating the ledger, commits, readiness, conflicts and rebase noise.
  2. A whole layer of id translation: about 190 call sites across reads, merge and readiness, plus the "created means `resource = logical`" guesswork.
  3. The need to re-point facts, endpoints and lineage at all. This also makes D1 the natural single path.
- **The cheaper alternatives do not remove the translation layer.** Lazy re-pointing (G) puts alias joins on Main reads. Logical-keyed facts under copy-on-write (H) leaves ORM ids physical.
- **Recommendation:**
  - Ship P0 and P1 now.
  - Proceed with P2–P5 for entities and relationships if P0 shows either of these: endpoint-only relationship forks (M8 and M11 together) are at least about 25% of a large branch's edits, or ledger mapping is a material share of branch read time (M13).
  - Keep copy-on-write for every other kind.
  - If neither holds, stop after P1. Today's layered merge is adequate, and the migration risk of 45 FK swaps is not worth taking for background minutes.
