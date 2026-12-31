"""Declarative branch policies for asynchronous actors."""

from __future__ import annotations

# Exhaustive inventory of every Dramatiq actor. Adding an actor without an
# explicit branch policy fails the sacred runtime contract. ``routed`` actors
# carry project_branch_id in their queue message and enter that scope before any
# project read/write. ``discovered`` actors perform one reviewed exact-id
# lookup before entering scope. ``branch_control`` actors operate on the
# branch control plane and enter the referenced branch before project work.
# ``viewer_bound`` actors restore the saved, currently admitted viewer's branch.
# ``main_only`` actors may never execute branch-owned project work.
ASYNC_ACTOR_BRANCH_POLICIES: dict[str, tuple[str, str]] = {
    "backend/workers/effective_memberships.py:certify_effective_memberships_actor": (
        "discovered",
        "Certification discovers the revision owner and locks its project before writing.",
    ),
    "backend/workers/function_previews.py:run_function_preview": (
        "routed",
        "the preview message enters the selected project branch before claiming its job, "
        "then revalidates the requesting person's project and tenant authority",
    ),
    "backend/workers/model_bundle_jobs.py:run_model_bundle_job": (
        "routed",
        "the job message enters the model's project branch before claiming the job, then "
        "revalidates the requesting person's authority to train the model",
    ),
    "backend/workers/app_build.py:build_public_app": (
        "main_only",
        "publication builds enter Main before reading the job or workspace and "
        "reject branch-owned jobs and workspaces",
    ),
    "backend/workers/model_qualifications.py:run_model_qualification": (
        "main_only",
        "qualification claims only system-admin jobs for an approved Main provider, "
        "then restores the initiating user and explicit Main scope for governed reads",
    ),
    "backend/workers/documents/file_upload.py:finalize_file_upload": (
        "routed",
        "the upload message restores its recorded branch before claiming the session, "
        "checking uploader authority, writing its file or deleting session-owned staging",
    ),
    "backend/workers/library_transfers.py:run_library_transfer": (
        "viewer_bound",
        "the exact claimed job holds an immutable viewer binding; planning and every "
        "content phase restore that viewer's current identity, tenant and selected branch",
    ),
    "backend/workers/access_aggregates.py:run_access_aggregate": (
        "main_only",
        "benchmark approval/publication is a project control-plane operation; enqueue and "
        "execution assert Main, and every structured source uses canonical Main ownership",
    ),
    "backend/workers/operations/project_deletions.py:run_project_deletion": (
        "main_only",
        "deletion is a project lifecycle operation; _run asserts Main before project "
        "access, deletion, or storage cleanup, and the durable job is control-plane state",
    ),
    "backend/workers/entity_source_extraction.py:extract_entity_source_facts_actor": (
        "discovered",
        "the actor resolves one exact persisted job, then enters its recorded branch before "
        "reading source links or writing entity facts",
    ),
    "backend/workers/video_storyboards.py:generate_video_storyboard": (
        "main_only",
        "storyboards are unbranched rows keyed by their file; the actor enters Main before "
        "reading its row and writes only that row and the blob derived from the file's bytes",
    ),
    "backend/workers/geo_elevation.py:fill_ground_elevations": (
        "routed",
        "elevation enrichment and geographic projections are branch-owned",
    ),
    "backend/workers/geo_space_time_search.py:run_geo_space_time_search": (
        "routed",
        "the search run freezes a policy-filtered candidate set in its selected branch",
    ),
    "backend/workers/entity_embedding_reconcile.py:run_entity_embedding_reconcile_actor": (
        "routed",
        "entity embeddings are branch-owned: the reconcile reads the branch's "
        "resolution contracts and entities and writes that branch's vectors",
    ),
    "backend/workers/site_models.py:validate_site_model": (
        "routed",
        "site-model versions and their source files are branch-owned project assets",
    ),
    "backend/workers/access_governance.py:drain_access_governance": (
        "main_only",
        "access rules classify Main records; branch copies follow their logical asset",
    ),
    "backend/workers/access_governance.py:prepare_view_as": (
        "main_only",
        "a view-as session's visibility is written for Main access tuples, as the drain does",
    ),
    "backend/workers/access_governance.py:prepare_guest_grants": (
        "main_only",
        "a guest's grants are written for Main access tuples, exactly as the drain does",
    ),
    "backend/workers/access_governance.py:drain_held_records": (
        "main_only",
        "held records are classified for Main access tuples, exactly as the drain does",
    ),
    "backend/workers/ontology_operations.py:run_ontology_operation_execution": (
        "routed",
        "every worker-backed operation execution carries its recorded checkout and "
        "enters that scope before reading or updating governed project entities",
    ),
    "backend/workers/agent_goals.py:continue_agent_goal": (
        "discovered",
        "durable goal recovery resolves the exact goal before entering its branch",
    ),
    "backend/workers/asset_graph.py:drain_asset_graph_queue": (
        "routed",
        "asset graph work is branch-owned",
    ),
    "backend/workers/audit/streaming.py:deliver_event": (
        "main_only",
        "tenant audit delivery control plane",
    ),
    "backend/workers/documents/file_promotion.py:promote_saved_file": (
        "routed",
        "stored-file promotion carries project_branch_id in its durable message and "
        "enters the selected namespace before reading the job/source or writing a document",
    ),
    "backend/workers/documents/workspace_reextract.py:reextract_workspace_text": (
        "routed",
        "document workspace content is branch-owned",
    ),
    "backend/workers/entity_resolution.py:run_entity_resolution_actor": (
        "routed",
        "resolution state and graph writes are branch-owned",
    ),
    "backend/workers/ingest.py:process_upload": (
        "routed",
        "uploaded assets and ingestion state are branch-owned",
    ),
    "backend/workers/ingest.py:process_datatable_upload": (
        "routed",
        "DataTable uploads are branch-owned",
    ),
    "backend/workers/ingest.py:process_bulk_upload": (
        "routed",
        "bulk uploaded assets and ingestion state are branch-owned",
    ),
    "backend/workers/ingest.py:process_connector_sync": (
        "routed",
        "explicit connector runs and outputs are branch-owned",
    ),
    "backend/workers/ingest.py:compute_connector_preview": (
        "routed",
        "connector previews are branch-owned",
    ),
    "backend/workers/ingest.py:compact_datatable_actor": (
        "routed",
        "DataTable files and transactions are branch-owned",
    ),
    "backend/workers/managed_pipelines.py:advance_managed_pipeline_run": (
        "routed",
        "workflow runs and outputs are branch-owned",
    ),
    "backend/workers/model_deployment_costs.py:reconcile_model_deployment_cost": (
        "discovered",
        "the actor resolves one exact deployment and enters its recorded branch before "
        "persisting billed-cost telemetry",
    ),
    "backend/workers/model_deployments.py:provision_model_deployment": (
        "discovered",
        "the actor resolves one exact deployment and enters its recorded branch before "
        "provisioning or updating live serving state",
    ),
    "backend/workers/model_deployments.py:reconcile_model_deployment": (
        "discovered",
        "the actor resolves one exact deployment and enters its recorded branch before "
        "reconciling provider and audit state",
    ),
    "backend/workers/model_deployments.py:stop_model_deployment": (
        "discovered",
        "the actor resolves one exact deployment and enters its recorded branch before "
        "deleting provider resources or committing terminal state",
    ),
    "backend/workers/model_inference_recovery.py:fail_abandoned_inference": (
        "discovered",
        "the actor resolves one exact inference request and enters its recorded branch "
        "before persisting terminal evidence",
    ),
    "backend/workers/model_inference_recovery.py:recover_admitted_inference": (
        "discovered",
        "the actor resolves one exact inference request and enters its recorded branch "
        "before retrying the admitted provider call",
    ),
    "backend/workers/modeling.py:reconcile_model_run": (
        "discovered",
        "the actor resolves one exact model run and enters its recorded branch before "
        "reconciling artifacts, telemetry, or model versions",
    ),
    "backend/workers/model_run_costs.py:reconcile_model_run_cost": (
        "discovered",
        "the actor resolves one exact model run and enters its recorded branch before "
        "persisting billed-cost telemetry",
    ),
    "backend/workers/modeling.py:submit_model_run": (
        "discovered",
        "the actor resolves one exact model run and enters its recorded branch before "
        "staging project data or mutating run state",
    ),
    "backend/workers/ontology_extraction.py:run_extraction_batch_actor": (
        "routed",
        "ontology extraction state and outputs are branch-owned",
    ),
    "backend/workers/ontology_summary.py:refresh_summary_projection": (
        "routed",
        "summary projections read and publish branch-scoped ontology materializations",
    ),
    "backend/workers/summary_integrity.py:verify_summary_integrity": (
        "routed",
        "summary integrity proofs read branch-scoped inputs and must match the queued branch",
    ),
    "backend/workers/read_cache_refresh.py:refresh_read_cache_project": (
        "routed",
        "stored entity reads are keyed by branch; the actor runs inside the branch scope the "
        "entries were read in and drops them if that branch is no longer active",
    ),
    "backend/workers/public_app_read_warm.py:warm_public_app_reads": (
        "main_only",
        "hosted-app reads are warmed inside the publication's read scope, which pins Main, "
        "exactly as a viewer's request reads",
    ),
    "backend/workers/property_facet_summary.py:refresh_property_facet_summary_actor": (
        "main_only",
        "the property-facet cache is Main-only by design; the actor enters "
        "selected_branch_scope(None) before computing or writing it, and a branch's "
        "edits are never reflected in this table (see facet_summary.py)",
    ),
    "backend/workers/profile_summaries.py:refresh_record_profile_summary": (
        "routed",
        "the message carries the branch the record was read in; the actor enters it before "
        "reading the record's evidence and stops when that branch is closed",
    ),
    "backend/workers/property_merge_proposals.py:refresh_merge_proposals_actor": (
        "main_only",
        "shared merge proposals are stored and served for Main only; the actor enters "
        "selected_branch_scope(None) before computing them, and a branch caller always "
        "computes its own (see merge_proposal_cache.py)",
    ),
    "backend/workers/operations/dr_drills.py:run_pitr_restore_drill": (
        "main_only",
        "system disaster-recovery control plane",
    ),
    "backend/workers/operations/dr_drills.py:run_object_storage_restore_drill": (
        "main_only",
        "system disaster-recovery control plane",
    ),
    "backend/workers/operations/datatable_restores.py:run_datatable_restore": (
        "discovered",
        "the actor resolves one exact restore run, then enters its recorded branch before "
        "reading a historical DataTable or committing a new current snapshot",
    ),
    "backend/workers/operations/project_artifact_recoveries.py:run_project_artifact_recovery": (
        "main_only",
        "operator-authorized production recovery control plane",
    ),
    "backend/workers/tenant_data_exports.py:run_tenant_data_export": (
        "main_only",
        "organization data export control plane: the actor enters "
        "selected_branch_scope(None) before any work and reads every branch's rows "
        "by raw statement, so the branch the request carried cannot narrow the export",
    ),
    "backend/workers/project_tenant_reassignment.py:run_project_tenant_reassignment_actor": (
        "main_only",
        "tenant ownership control plane: the actor enters selected_branch_scope(None) "
        "before any work, so the branch the request happened to carry cannot resolve "
        "the project to a branch working copy. Ownership is not branch-owned state -- "
        "the re-stamp covers every branch's rows in one pass, by raw statement, "
        "outside any branch's overlay",
    ),
    "backend/workers/main_compaction.py:run_main_compaction_actor": (
        "main_only",
        "Main compaction relabels a merged member's rows to base; the actor enters "
        "selected_branch_scope(None) and writes only by raw statement on Main",
    ),
    "backend/workers/project_branch_readiness.py:refresh_branch_readiness_actor": (
        "branch_control",
        "stores one branch's merge readiness after a commit; the actor enters "
        "selected_branch_scope(None) and the checks enter the branch themselves, as a merge's do",
    ),
    "backend/workers/project_branches.py:run_project_branch_actor": (
        "branch_control",
        "governed branch merge and delete control plane",
    ),
    "backend/workers/schedules/tasks.py:run_manual_scheduled_task": (
        "main_only",
        "system scheduled-task control plane",
    ),
    "backend/workers/schedules/tasks.py:run_scheduled_task_on_worker": (
        "main_only",
        "system scheduled-task claims use the same control-plane runner as manual dispatch",
    ),
    "backend/workers/schedules/tasks.py:plan_health_compute_run": (
        "main_only",
        "tenant health planning control plane",
    ),
    "backend/workers/schedules/tasks.py:process_health_compute_batch": (
        "main_only",
        "tenant health compute control plane",
    ),
    "backend/workers/tabular_mapping_purge.py:run_tabular_mapping_purge_actor": (
        "routed",
        "mapping purge state and effects are branch-owned",
    ),
    "backend/workers/agent_tasks.py:execute_agent_task_node": (
        "routed",
        "agent-task node execution carries its pipeline branch and enters that scope before "
        "reading or writing managed-pipeline state",
    ),
    "backend/workers/tabular_materialization_actor.py:run_quick_materialization_actor": (
        "routed",
        "ontology projection state and effects are branch-owned",
    ),
    "backend/workers/tabular_materialization_actor.py:run_tabular_materialization_actor": (
        "routed",
        "ontology projection state and effects are branch-owned",
    ),
    "backend/workers/tabular_property_index.py:run_tabular_property_index_actor": (
        "routed",
        "typed-property index state and effects are branch-owned",
    ),
}
