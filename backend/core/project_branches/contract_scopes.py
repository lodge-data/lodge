"""Declarative branch-scope and cross-branch lookup policies."""

from __future__ import annotations

EXACT_BRANCH_SCOPE_TABLES = frozenset(
    {
        "agent_engagements",
        "agent_search_explorations",
        "asset_avatars",
        "asset_edge_corrections",
        "asset_edges",
        "asset_graph_executions",
        "asset_materializations",
        "asset_provenance_operations",
        "asset_unit_provenance",
        "collab_documents",
        "connector_stream_states",
        "connector_sync_previews",
        "conversation_agent_goals",
        "conversation_workspace_tabs",
        "conversations",
        "data_table_restore_runs",
        "domain_events",
        "entity_document_contributions",
        "entity_brief_snapshots",
        "entity_geo_positions",
        "entity_profiles",
        "entity_resolution_candidates",
        "entity_resolution_checkpoints",
        "entity_resolution_decisions",
        "entity_resolution_runs",
        "entity_resolution_run_leases",
        "engineering_verification_dispositions",
        "engineering_verification_refresh_states",
        "file_upload_sessions",
        "ingestion_jobs",
        "managed_pipeline_backfills",
        "managed_pipeline_run_events",
        "managed_pipeline_run_nodes",
        "managed_pipeline_runs",
        "managed_pipeline_writeback_effects",
        "messages",
        "ontology_entity_contributions",
        "ontology_extraction_batch_documents",
        "ontology_extraction_batches",
        "ontology_extraction_reviews",
        "ontology_graph_fact_proposals",
        "ontology_operation_executions",
        "ontology_operation_events",
        "ontology_operation_input_snapshots",
        "ontology_object_state_transitions",
        "ontology_operation_runs",
        "ontology_projection_runs",
        "ontology_property_provenance",
        "ontology_property_values",
        "ontology_raw_observations",
        "ontology_relationship_contributions",
        "ontology_snapshots",
        "ontology_source_watchers",
        "site_model_versions",
        "source_writebacks",
        "summary_projection_snapshots",
        "summary_projection_partitions",
        "site_model_entity_geometries",
        "spatial_frame_transforms",
        "spatial_world_snapshots",
        "ontology_vocabulary_decisions",
        "operation_progress",
        "quality_runs",
        "tabular_ontology_mapping_purge_runs",
        "tabular_ontology_materialization_runs",
        "transform_approval_proposals",
        "workflow_agent_task_run_manifests",
        "function_run_manifests",
        "workspace_snapshots",
        "workspace_thumbnails",
    }
)

CROSS_BRANCH_LOOKUP_MODULES: dict[str, str] = {
    "backend/api/managed_pipelines/project_branch_review.py": (
        "Operation labels use only run IDs from the access-filtered review page, with both "
        "the run and its definition bound to the reviewed project."
    ),
    "backend/modules/project_branches/review_access.py": (
        "Distinguish operation definitions from runs for the review's bounded IDs, limited "
        "to the reviewed project and definitions owned by Main or the reviewed branch."
    ),
    "backend/modules/modeling/shared_compute.py": (
        "Shared deployment selection and readiness require Main ownership and the same "
        "tenant. Retirement checks active consumers of the exact host across that tenant."
    ),
    "backend/modules/ontology/overlap.py": (
        "Compare the project's active relationship and operation types with Main-owned definitions."
    ),
    "backend/modules/ontology/resolution/branch_resolution_rebase.py": (
        "Rebase selects the latest run in the branch's project owned by that branch, then Main."
    ),
    "backend/modules/project_branches/branch_catalog_summary.py": (
        "Count active goals grouped by the branch IDs visible in the catalog."
    ),
    "backend/modules/project_branches/branch_overlap_checks.py": (
        "Review compares the selected project's branch-owned changes with Main."
    ),
    "backend/core/tables/ingestion/replace_lineage.py": (
        "Replace reads the target table’s owned producer edges and its branch transactions."
    ),
    "backend/modules/ontology/operations/run_request_keys.py": (
        "Retries lock one actor’s project key and verify the request digest including branch."
    ),
    "backend/modules/ontology/resolution/decision_repair_replay.py": (
        "Replay selects visible decisions then streams only those decision IDs."
    ),
    "backend/modules/ontology/tabular_mapping/materialization/unchanged_input.py": (
        "Read the last successful input for the exact mapping and its owner."
    ),
    "backend/modules/ontology/tabular_mapping/purge_admission.py": (
        "Worker admission counts competing jobs and claims one persisted purge under a row lock."
    ),
    "backend/modules/ontology/value_history/branch_lineage.py": (
        "A value's history on a branch reads the branch's own change rows plus Main's, "
        "cut at the fork for a record the branch forked; row security stays active."
    ),
    "backend/modules/public_apps/app_data/lineage.py": (
        "Lineage batches edges for admitted downstream assets with an explicit branch scope."
    ),
    "backend/core/ontology/branch_asset_reads.py": (
        "metadata reads resolve an exact asset and its logical id with tenant row security, "
        "then return only the selected branch's visible row in the same project and tenant; "
        "the calling route enforces asset access before disclosure"
    ),
    "backend/modules/project_branches/type_content_integrity.py": (
        "merge checks read only the tracked type ids in the admitted branch, project and "
        "tenant to compare their current fingerprints; tenant row security remains active"
    ),
    "backend/modules/managed_pipelines/definitions/connection_access.py": (
        "pipeline save resolves only the requested connector ids in the active branch, "
        "bound to the project and tenant, before checking the owner's connection grants; "
        "tenant row security remains in force"
    ),
    "backend/modules/ontology/projection/queue_estimates.py": (
        "queue start estimates read run sizes and timestamps only, never content: finished "
        "runs of the caller's own project or tenant, and the live and queued runs of the exact "
        "project and branch id the estimated run belongs to; tenant row security remains active"
    ),
    "backend/core/ontology/branch_lookup.py": (
        "branch routing looks up only the project and status of the exact branch id; "
        "the caller uses that metadata to validate its route"
    ),
    "backend/modules/ontology/computed_values/inputs.py": (
        "input capture reads only exact physical entity ids an operation or pipeline run "
        "already read or wrote, and provenance rows keyed to that run's id and tenant, "
        "then maps working copies to logical ids; RLS remains active"
    ),
    "backend/modules/ontology/computed_values/status.py": (
        "staleness reads bind the current branch's change records and owned_by_clause "
        "for working copies, branch_scope_clause for inherited rows, the entity's owner, "
        "project, and tenant for provenance, and exact producer run ids for re-run details"
    ),
    "backend/modules/ontology/resolution/cannot_link_guard.py": (
        "merge conflict details load exact decision ids derived from protected edges "
        "already scoped to the supplied project, tenant, and entity type; RLS remains active"
    ),
    "backend/modules/ontology/tabular_mapping/materialization/predecessor_orphans.py": (
        "predecessor cleanup resolves exact mapping and entity ids in the current branch "
        "before archiving project- and tenant-scoped working copies"
    ),
    "backend/modules/ontology/tabular_mapping/replacement.py": (
        "mapping replacement resolves the logical id of an exact mapping in the "
        "current branch before matching predecessor mappings"
    ),
    "backend/modules/ontology/timeseries/direct_access.py": (
        "governed history permission checks load exact source ids, including originals "
        "shadowed by branch copies, with database row security still in force"
    ),
    "backend/core/ontology/branch_change_tracking.py": (
        "cascade ledger collection selects tracked children of exact deleted parent ids "
        "and explicitly binds the active owning branch; tenant RLS remains in force"
    ),
    "backend/core/ontology/purge/statements.py": (
        "purge ledger collection selects only the supplied row ids in the authorized "
        "project and active owning branch; tenant RLS remains in force"
    ),
    "backend/modules/project_branches/merge_leftover_types.py": (
        "merge recovery resolves the admitted Main member's exact residual branch, "
        "bound to the same project; tenant RLS remains in force"
    ),
    "backend/api/connectors/account_uses.py": (
        "lists the Main-owned pipelines syncing connections the caller already passed "
        "the connection read checks for, by exact connection ids and project; Main is "
        "bound with main_owned_clause whichever branch is selected, and each pipeline "
        "is shown only after pipeline.read and record admission in its project"
    ),
    "backend/core/agent/goal_wait_subjects.py": (
        "bounded goal sweeps revisit exact subject ids admitted by the branch-scoped park "
        "probe, and recheck each recorded project and owning tenant before waking a goal"
    ),
    "backend/core/ontology/provenance/document_citations.py": (
        "document-citation reads retain explicit entity ids, tenant, project, quoted "
        "document rows and canonical authorized-owner predicates while RLS remains active; "
        "they do not admit unrelated branch evidence"
    ),
    "backend/core/ontology/provenance/property_sources.py": (
        "bounded property-source discovery retains explicit entity ids, tenant, project, "
        "active status and canonical authorized-owner predicates; implicit raw labels "
        "must not hide accepted Main member evidence, and RLS remains active"
    ),
    "backend/core/ontology/provenance/read.py": (
        "provenance/profile reads retain exact entity or relationship, property, tenant, "
        "project and canonical authorized-owner predicates while RLS remains active; "
        "they do not admit unrelated branch evidence"
    ),
    "backend/modules/modeling/serving_cost.py": (
        "policy spend and request quotas aggregate across every branch of the policy's "
        "tenant (and project, when the policy is project-scoped), because branches using "
        "one Main deployment share its budget and limits; only sums and counts are read, "
        "never a deployment or request row"
    ),
    "backend/modules/modeling/runner_inference.py": (
        "registered runner discovery reads an exact request branch or at most ten waiting "
        "request ids in its tenant, then restores each saved branch before full row, "
        "reader, identity and lease checks; discovery never returns the payload"
    ),
    "backend/modules/ontology/lineage_maintenance/pipeline_steps.py": (
        "operator lineage backfill pages terminal runs by id, with optional tenant/project "
        "filters, then processes each run inside its recorded branch scope"
    ),
    "backend/modules/ontology/projection/fair_queue.py": (
        "global worker admission reads only run ids, ownership, and scheduling timestamps "
        "to assign fair turns across tenants and branches; claims retain their exact scope"
    ),
    "backend/modules/ontology/projection/materialization_run_cancellation.py": (
        "mapping lifecycle cancellation finds only queued runs naming the exact physical "
        "inactive mapping; branch working copies have distinct mapping ids, so inherited "
        "Main mappings and sibling mappings are not confused"
    ),
    "backend/modules/project_branches/scope_refusals.py": (
        "finds only the Main-owned row a branch lookup missed, in the checked-out "
        "branch's own project, so a branch write to a Main run or decision can be "
        "refused with a 409 that says to switch to Main; the caller authorizes the "
        "row before revealing it and never writes it"
    ),
    "backend/modules/ontology/timeseries/summary_snapshot_store.py": (
        "orphan collection runs unattended with no branch scope and lists snapshots "
        "across every branch by shape id and age, deleting only those no registry entry "
        "names; a scoped read would see only Main's and leave an abandoned branch's "
        "snapshots forever. Payloads are never read"
    ),
    "backend/modules/ontology/tabular_mapping/writer_admission.py": (
        "System worker admission checks only the existence of live writers across "
        "branches to prevent global purge/materialization overlap; no run identifiers "
        "or contents escape the check, and claims still use their recorded scope"
    ),
    "backend/modules/object_storage/legacy_tenant_references.py": (
        "Operator storage migration reads every branch's blob-referencing rows so "
        "branch-owned legacy objects are copied too; each copy is owned by the row's "
        "own tenant or project, and no row contents are returned beyond object keys"
    ),
    "backend/scripts/backfills/backfill_function_run_input_lineage.py": (
        "Operator backfill pages snapshots for one explicit project, verifies each "
        "against its owning run, and records lineage inside that run's branch scope; "
        "dry runs roll back and applying requires an explicit flag"
    ),
    "backend/modules/ontology/tabular_mapping/materialization/time_series_sqlite.py": (
        "SQLite source finalization bypasses the implicit branch filter only to read "
        "rows owned by the exact current branch; both queries also restrict the "
        "mapping, project, and tenant before updating source state"
    ),
    "backend/api/asset_lineage_graph/edges.py": (
        "Main's lineage edges are read as one arm per owner (base and each merged "
        "member) restricted to the requested tenant; the arms name exactly Main's "
        "rows, so the ambient filter would only add the owner OR back"
    ),
    "backend/api/asset_lineage_graph/full_upstream.py": (
        "the full upstream closure reads each reached asset's edges as one arm per "
        "Main owner (base and each merged member, read as a literal list) or, under "
        "a selected branch, through tenant_filter's Main-plus-branch clause; every "
        "arm also restricts the requested tenant, so no other branch's edge is read"
    ),
    "backend/modules/ontology/tabular_mapping/identifiers/observation_cleanup.py": (
        "the claim-id page names its owner itself: Main's base and merged-member "
        "arms, or the current branch's label; no other branch's claim is read"
    ),
    "backend/modules/notifications/dispatch.py": (
        "person-owned inbox requires the recipient; source events are joined only "
        "through that recipient's deliveries with tenant equality"
    ),
    "backend/modules/lineage/service/traversal.py": (
        "Read-only traversal explicitly restricts edges to the requested tenant and "
        "Main/selected-branch overlay so inherited assets retain their provenance; "
        "every other branch stays excluded and write isolation remains exact."
    ),
    "backend/core/ops/tasks/system/materialization_scratch_reclamation.py": (
        "global maintenance checks one active run across branches to defer scratch cleanup"
    ),
    "backend/core/ops/tasks/retention/upload_sessions.py": (
        "the unattended sweep reclaims expired chunked-upload staging across every "
        "branch: it runs with no branch scope, and a scoped read would see only Main "
        "sessions and then delete a live branch upload's staged parts as orphans. It "
        "reads staging and checks the exact project, tenant and object key across "
        "branches to avoid deleting a stored file that still references it."
    ),
    "backend/core/ingestion/connector_staging_owner.py": (
        "project deletion checks for staging owners across a locked project, and "
        "failed transfers check exact project, tenant and object keys across branches "
        "before deleting bytes; neither operation reads unrelated project content"
    ),
    "backend/modules/ontology/identity_resolution/revisions/revision_helpers.py": (
        "revision numbers are drawn across Main and every branch of one project (a max, "
        "under the project revision lock), so a merge that promotes a branch's revisions "
        "never collides on uq_entity_graph_revision_number; no row is returned"
    ),
    "backend/modules/ontology/projection/materialization_run_kind.py": (
        "tenant admission counts one tenant's live and offered runs across every branch, "
        "because they share its worker cap; only the count is read, never a run row"
    ),
    "backend/modules/ontology/source_writeback/ledger.py": (
        "source links read only the source path of the exact table ids named by write-back "
        "rows the caller already loaded; tenant RLS remains in force"
    ),
    "backend/modules/ontology/source_writeback/merge_writeback.py": (
        "a merge moves the merging branch's own queued edits, bound to its project and "
        "branch or to exact row ids, and the bounded worker sweep selects only Main-owned "
        "queued edits with main_owned_clause"
    ),
    "backend/modules/ontology/projection/materialization_progress.py": (
        "worker progress reads one exact run fenced by its lease token and claimed status"
    ),
    "backend/modules/ontology/tabular_mapping/materialization/receipt_correction.py": (
        "operator receipt correction requires exact run, tenant and project, then enters "
        "the stored run branch before applying the mapping admission lock"
    ),
    "backend/workers/tabular_materialization_actor.py": (
        "worker recovery enumerates materialization runs across branch scopes before "
        "entering each run's exact scope"
    ),
    "backend/api/workspaces/thumbnails.py": (
        "the system snapshotter discovers and updates captures for every exact "
        "branch workspace; authenticated image requests resolve one exact capture "
        "by globally unique workspace id because image requests carry no branch header"
    ),
    "backend/modules/assets/workspace_enrichment.py": (
        "listing enrichment reads captures for workspace ids the caller can already "
        "see, bounded to those ids and the current project. Workspaces are "
        "copy-on-write, so an inherited workspace IS the Main row and its capture "
        "hangs off the Main id; a branch-scoped read would blank the thumbnail of "
        "every workspace the branch had not touched. The id set is the boundary -- "
        "a branch-owned copy has its own id and wins naturally, and no capture is "
        "reachable for a row the caller could not already list"
    ),
    "backend/core/spatial/site_model_scope.py": (
        "site-model reads inherit immutable Main geometry while branch writes remain isolated"
    ),
    "backend/core/spatial/reconstruction.py": (
        "reconstruction resolves each requested logical Main entity through the selected "
        "branch change map before creating an exact-scope working copy"
    ),
    "backend/api/asset_lineage_graph/branch_filter.py": (
        "overlay lineage reads suppress Main resources replaced on the checked-out branch"
    ),
    "backend/api/managed_pipelines/project_branch_switch_lock.py": (
        "bounded branch lifecycle lookup"
    ),
    "backend/api/research/conversation_runtime.py": (
        "authorized exact conversation stop/reconnect"
    ),
    "backend/core/agent/project_branch_tool.py": (
        "authorized exact branch-runtime inspection and cancellation"
    ),
    "backend/core/agent/goal_state.py": "durable goal recovery by exact conversation id",
    "backend/core/agent/goal_wait.py": (
        "the parked-goal sweep enumerates waiting goals and their awaited terminal "
        "events across every branch, then re-enters each goal's own recorded scope "
        "before waking it; a goal parked in a branch is otherwise invisible to the "
        "unscoped scheduler and would sit until its deadline"
    ),
    "backend/core/agent/ontology_operation_control_tool.py": (
        "enumerating operation runs to find a stale one blocking a target; the "
        "run needing cleanup is usually in a branch the caller is not in"
    ),
    "backend/core/agent/ontology_workspace/tabular_controls.py": (
        "read-only diagnosis of an id that resolved to nothing, so the agent can say "
        "'that is another branch's copy' instead of 'no such table'; the row is never "
        "returned to the caller, only its name is quoted back in the error"
    ),
    "backend/core/ontology/branch_scope.py": (
        "central reviewed overlay and exact-scope enforcement boundary"
    ),
    "backend/core/runtime/recovery.py": (
        "bounded lifecycle recovery enumerates eligible branch scopes before entering each "
        "scope for fenced status transitions"
    ),
    "backend/core/runtime/progress.py": (
        "exact run-id and lease-token progress writes may be called from native threads "
        "without ambient branch ContextVar state"
    ),
    "backend/modules/asset_graph/assets/document_vector_queue.py": (
        "the pending-embedding sweep lists the organizations with documents waiting for a "
        "search model, then reads each one's waiting document ids and branch ids under that "
        "organization's tenant scope, and queues each vectors run in the document's own "
        "branch; it discloses nothing to a caller"
    ),
    "backend/core/ops/tasks/system/asset_graph_sensors.py": (
        "scheduler discovers due branch retries, then drains each under its exact branch scope"
    ),
    "backend/modules/managed_pipelines/definitions/branching.py": (
        "copy-on-write lookup of the selected Main pipeline"
    ),
    "backend/modules/managed_pipelines/definitions/service.py": (
        "pipeline overlay resolves a logical Main id to its branch working copy"
    ),
    "backend/modules/modeling/recovery.py": (
        "the model recovery sweep reads only the branch ids holding due lifecycle or cost "
        "rows, then claims each row inside its exact branch scope"
    ),
    "backend/modules/modeling/retained_inputs.py": (
        "a current reader re-checks a Main-owned run's original input: one table id and one "
        "transaction id from the run's own bindings, pinned to its project and tenant, used "
        "only when both are Main-owned or the table's current Main identity admits them"
    ),
    "backend/modules/project_branches/merge_operation_types.py": (
        "merge-time existence checks for one operation type definition, each pinned to an "
        "exact scope -- one to the merging branch, one to Main -- and each returning a bool "
        "rather than the row, for an id taken from the branch's own commit ledger"
    ),
    "backend/modules/project_branches/branch_resource_integrity.py": (
        "branch integrity checks compare recorded resources across their exact namespaces"
    ),
    "backend/modules/lineage/service/edges.py": (
        "an emitter may resolve only its own exact user-owned conversation across branch scope; "
        "the normal project and tenant endpoint equality checks still apply"
    ),
    "backend/modules/ontology/operations/execution_cancellation.py": (
        "cancellation status reads are bounded by the globally unique ids of operation "
        "runs the caller already has permission to see; tenant row security still applies"
    ),
    "backend/modules/ontology/operations/type_revisions.py": (
        "the newest revision of one operation type, keyed by a type id the caller already "
        "resolved in its own scope; a revision always carries its type's label, so the "
        "unscoped read returns exactly that type's history and revision numbers stay "
        "unique per type"
    ),
    "backend/modules/ontology/operations/run_scope.py": (
        "resolving an operation run by id for a decision; exact scope governs "
        "enumeration and mutation, not id resolution, and the mutation still "
        "runs inside the run's own recorded checkout. Note the consequence: a "
        "caller standing in a branch can execute a Main run, and its external "
        "effects land for real. That is not new authority -- the same caller "
        "reaches the same run by dropping the branch header, and project role "
        "is the boundary either way -- but 'work done in a branch stays in the "
        "branch' does not constrain a decision taken by id"
    ),
    "backend/workers/entity_source_extraction.py": (
        "the actor resolves one exact queued job across branch namespaces, then enters the "
        "job's recorded scope before reading source links or writing facts"
    ),
    "backend/modules/ontology/operations/object_state.py": (
        "entity copy-on-write clones only adjacent Main relationships into the checked-out branch"
    ),
    "backend/modules/ontology/spatial/merged_identities.py": (
        "site-model version numbering reads the merged facility's models bound to the exact "
        "owners being numbered (Main and/or one branch) so shadowed Main versions count; "
        "rows are never returned beyond the requested models"
    ),
    "backend/modules/ontology/resolution/stable_identity_consolidation.py": (
        "Main identity consolidation performs a bounded read-only safety scan for active branch "
        "overlays touching the asserted entity cohort"
    ),
    "backend/modules/project_branches/branch_checks_regular.py": (
        "merge readiness resolves branch-local relationship endpoints to their exact "
        "ledger-recorded Main identities; read-only and bounded to the checked-out branch"
    ),
    "backend/modules/project_branches/branch_checks_mapping_references.py": (
        "merge readiness reads the project's Main mappings and the merging branch's own "
        "to find references the merge would strand; read-only and bounded to that branch"
    ),
    "backend/modules/project_branches/branch_conflicts.py": (
        "merge-readiness conflict detection compares committed branch rows with "
        "current Main; read-only and bounded to one branch's newest commit"
    ),
    "backend/modules/project_branches/merge_layered_recheck.py": (
        "the layered merge flip locks and fingerprints the Main rows its copy-on-write "
        "edits land in; bounded to the merging branch's committed edits"
    ),
    "backend/modules/project_branches/rebase.py": (
        "rebase reads the Main row an edit was branched from to replay that edit "
        "onto Main's current state; bounded to the branch's own copy-on-write changes"
    ),
    "backend/modules/project_branches/copy_on_write.py": (
        "copy-on-write resolves and snapshots one selected Main resource"
    ),
    "backend/modules/ontology/tabular_mapping/materialization/existing_entities.py": (
        "bounded entity cache resolves branch working copies through the branch-change ledger "
        "before loading each exact entity window"
    ),
    "backend/modules/project_branches/copy_on_write_bulk.py": (
        "bounded copy-on-write resolves branch working copies and their Main predecessors "
        "through the exact branch-change ledger"
    ),
    "backend/modules/ontology/entity_refs.py": (
        "reads the working copy the selected branch forked for a requested Main id, bound to "
        "the selected branch's own id, so a redirect or tombstone read sees what the branch sees"
    ),
    "backend/modules/project_branches/discard.py": (
        "authorized recovery validates exact uncommitted graph overlays and their Main "
        "predecessors before dependency-safe removal"
    ),
    "backend/modules/project_branches/merge_authored.py": (
        "governed merge promotes exact branch-owned authored resources and the rows they cite"
    ),
    "backend/modules/project_branches/merge_resources.py": "governed branch commit promotion",
    "backend/modules/project_branches/merge_pipeline_graph.py": (
        "governed promotion reads the exact committed branch graph and its Main predecessor"
    ),
    "backend/modules/project_branches/merged_mapping_state_repair.py": (
        "operator repair of one merged member: reads that member's mapping ledger and "
        "every run of its promoted mappings (branch and Main) to carry their history"
    ),
    "backend/modules/project_branches/merge_datatables.py": (
        "governed merge moves a committed datatable working copy's exact branch-owned "
        "transactions, pointers and checkouts onto its Main row"
    ),
    "backend/scripts/repairs/repair_hidden_branch_rows.py": (
        "operator repair reads a merged branch's exact untracked rows and promotes them "
        "through promote_change"
    ),
    "backend/modules/project_branches/merge_resolution_contracts.py": (
        "governed merge enumerates the exact branch-owned resolution contracts before "
        "carrying their policy, and the name rules approved in the branch, onto Main"
    ),
    "backend/modules/realtime/collab_fence.py": (
        "fences the realtime editor cache of one owner (Main at merge) for one asset, "
        "read across labels because the merge runs outside any branch scope"
    ),
    "backend/modules/project_branches/merge_resolution_history.py": (
        "governed merge maps the exact branch-owned resolution contract versions to Main's "
        "version, so promoted runs name a contract Main can see"
    ),
    "backend/modules/project_branches/merge_model_versions.py": (
        "governed merge renumbers a promoted model's exact branch-owned versions after Main's"
    ),
    "backend/modules/project_branches/merge_operation_runs.py": (
        "governed merge resolves operation audit targets through the exact branch change ledger"
    ),
    "backend/modules/project_branches/merge_provenance.py": "governed branch provenance promotion",
    "backend/modules/project_branches/merge_vocabulary.py": (
        "governed merge adopts the branch's exact property definitions into Main's vocabulary"
    ),
    "backend/modules/project_branches/purge.py": (
        "post-merge cleanup enumerates exact branch-owned state before removal"
    ),
    "backend/workers/agent_goals.py": "worker recovery by exact goal id",
    "backend/workers/model_deployment_costs.py": (
        "cost recovery resolves one globally unique deployment id only to recover its "
        "recorded branch before any scoped write"
    ),
    "backend/modules/modeling/runner_protocol.py": (
        "a runner's claim lists waiting self-hosted runs of its own tenant across branches "
        "only to learn each run's recorded branch, then claims it inside that branch"
    ),
    "backend/workers/model_run_scope.py": (
        "the run scope decorator resolves one globally unique run id only to recover its "
        "recorded branch before staging, reconciliation, and finalization"
    ),
    "backend/workers/model_deployment_scope.py": (
        "the deployment scope decorator resolves one globally unique deployment id only to "
        "recover its recorded branch before provider reconciliation"
    ),
    "backend/workers/operations/datatable_restores.py": (
        "the restore worker resolves one globally unique restore run id only to recover its "
        "recorded branch before reading or writing table history"
    ),
    "backend/workers/model_inference_recovery.py": (
        "inference recovery resolves one globally unique request id only to recover its "
        "recorded branch before evidence writes"
    ),
    "backend/workers/model_run_costs.py": (
        "cost recovery resolves one globally unique run id only to recover its recorded "
        "branch before billed-cost writes"
    ),
    "backend/modules/tenants/data_export_archive.py": (
        "an organization data export lists every data table of its one organization on every "
        "branch, because the organization owns all of them and the export is its whole data"
    ),
}
