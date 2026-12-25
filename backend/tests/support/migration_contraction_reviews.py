"""Review records for the migration contraction ratchet.

``backend/tests/unit/admin/test_migration_backward_compatibility.py`` fails on any
migration whose ``upgrade()`` removes or renames a schema object unless the
migration is recorded here. Record a new migration in ``REVIEWED_CONTRACTIONS``
only after confirming, from git history, that the last application caller of
every object it removes was gone in an earlier release.
"""

from __future__ import annotations

# Contractions reviewed as safe: the last application caller of each removed
# object was gone before the migration ran, or the object survives under its
# name. Append with the reason.
REVIEWED_CONTRACTIONS: dict[str, str] = {
    "0321_entity_search_terms.py": (
        "Drops only a stray public.entity_search_terms composite type left without its "
        "table; no application code named entity_search_terms before this migration."
    ),
    "0508_tabular_relationship_bundles.py": (
        "Renames ontology_relationship_evidence to _compact, then recreates a view with "
        "the original name and columns in the same upgrade; readers keep the name."
    ),
    "0530_profile_source_digest.py": (
        "lodge_profile_digest aggregate and its step function were never called by "
        "application code (checked at this migration and its parent)."
    ),
    "0533_profile_timestamp_precision.py": (
        "Same lodge_profile_digest aggregate as 0530; no application caller at this migration."
    ),
    "0600_generated_adoption_triggers.py": (
        "lodge_adopt_main_member_* are trigger functions dropped with their triggers; "
        "application code never called them."
    ),
    "0699_unified_access_operations.py": (
        "Search-term writers moving to lodge_private are trigger functions only; "
        "lodge_inherit_history_access is recreated with the same signature in the same SQL file."
    ),
    "0700_canonical_asset_audiences.py": (
        "lodge_private.migrate_audience_grant is a migration-only conversion helper; no "
        "application code ever called it."
    ),
    "0704_legacy_marking_sources.py": (
        "lodge_private.import_marking_clearance is a migration-only conversion helper; no "
        "application code ever called it."
    ),
    "0715_table_storage_references.py": (
        "Drops lodge_private.migration_0715_backfill_progress, the scratch table the same "
        "upgrade creates."
    ),
    "0754a_entity_embedding_inference_custody.py": (
        "The flagged DROP COLUMN schema_markings is on the remove_serving_schema branch, "
        "which only downgrade() takes (upgrade passes enabled=True)."
    ),
    "0812_edit_ledger.py": (
        "lodge_private.merge_protected_profile_state had no application caller at this "
        "migration or its parent."
    ),
    "0814_drop_schema_reference_columns.py": (
        "ontology_schemas.referenced_*_ids were unmapped by a release that deployed "
        "before this migration; no running code selects them."
    ),
    "0846_tenant_asset_size_bigint.py": (
        "tenant_asset_inventory and tenant_asset_statuses are recreated with the same "
        "names and argument types by the 0846 SQL the same upgrade installs."
    ),
    "0895_access_waiting_record_types.py": (
        "The dropped function is recreated in the same upgrade with the same name, "
        "arguments and result columns."
    ),
    "0911_read_input_observed_changes.py": (
        "The replaced function was only called by the 0909 trigger functions, which the "
        "same upgrade recreates; application code never called it."
    ),
    "0927_app_template_source.py": (
        "Replaces a unique constraint. Reviewed after it "
        "ran: every deployment was past it before the first public release, so no older "
        "release can meet it."
    ),
    "0935_personal_gmail_login.py": (
        "Drops the retired Gmail App Password timestamp. Reviewed after it "
        "ran: every deployment was past it before the first public release, so no older "
        "release can meet it."
    ),
    "0937_app_template_versions.py": (
        "Moves an install's template snapshot into app_template_versions. Reviewed after it "
        "ran: every deployment was past it before the first public release, so no older "
        "release can meet it."
    ),
    "0951_free_signup.py": (
        "Drops and renames the retired card-step columns of self_serve_signups. Reviewed after it "
        "ran: every deployment was past it before the first public release, so no older "
        "release can meet it."
    ),
}

# Already applied everywhere; the review could NOT confirm that the last
# application caller was gone a release earlier. Each removed its callers in
# the same release, so the previous release could fail during the deploy
# window. Kept so the ratchet passes. Never add a new migration here.
UNCONFIRMED_CONTRACTIONS: dict[str, str] = {
    "0302_entity_embeddings_dim_1024.py": (
        "entity_embeddings.embedding was dropped and re-added at 1024 dims in the same "
        "release that changed the encoder; the old release wrote 768-dim vectors."
    ),
    "0309_remove_docx_pipeline_templates.py": (
        "The DocumentTemplate model still mapped document_templates at the migration's own commit."
    ),
    "0314_rename_entity_vector_collection.py": (
        "ENTITY_VECTOR_COLLECTION moved to entity_profile_vectors in the same release "
        "as the rename."
    ),
    "0398_unify_project_branch_runtime.py": (
        "The simulation_* tables and columns lost their callers in the same release."
    ),
    "0673_drop_slack_webhook_configs.py": (
        "The slack_webhook_configs model and notifier were removed in the same release."
    ),
    "0709_retire_legacy_access.py": (
        "Legacy subject/marking/audience tables and has_policy_carrier lost their callers "
        "in the same release."
    ),
    "0764_asset_sharing_editors.py": (
        "lodge_update_asset_sharing changed its fifth argument from boolean to text in the "
        "same release; the previous release's call no longer resolves."
    ),
    "0784_drop_connection_schedules.py": (
        "The connector schedule columns lost their callers in the same release."
    ),
    "0888_access_serves_committed.py": (
        "refresh_barrier.py called lodge_pending_access_projects until this release "
        "(a drained worker of the previous release can fail with UndefinedFunction)."
    ),
}

# Migrations whose only contractions are alembic helper calls, recorded when
# this ratchet was first frozen. They predate per-migration review.
GRANDFATHERED_HELPER_CONTRACTIONS: frozenset[str] = frozenset(
    {
        "0032_network_workspace_and_seed_refs.py",
        "0096_pinned_version_restrict.py",
        "0098_project_delete_cascade.py",
        "0126_document_workspace_conversation_kind.py",
        "0133_transform_conversation_kind.py",
        "0163_spreadsheet_workspace_kind.py",
        "0170_analysis_workspace_kind.py",
        "0171_drop_conversation_current_workspace.py",
        "0172_analysis_workspace_tabs_kind.py",
        "0176_geographic_workspaces.py",
        "0187_rename_materialized_json_to_legacy_blocknote_json.py",
        "0191_asset_edge_downstream_locator.py",
        "0196_managed_transform_kind.py",
        "0211_ai_agent_transform_operation.py",
        "0213_bi_workspace_tabs_kind.py",
        "0218_asset_border_ontology_contracts.py",
        "0224_remove_legacy_entity_resolution_paths.py",
        "0239_project_scoped_network_projection.py",
        "0240_projection_cache_remove_child_fks.py",
        "0246_decouple_relationship_contributions_from_read_model.py",
        "0248_drop_projection_child_project_ids.py",
        "0256_pipeline_docx_writebacks.py",
        "0257_dr_drills_queued_status.py",
        "0259_dr_drills_cancelled_status.py",
        "0260_object_storage_drill_progress_cancel.py",
        "0270_drop_role_templates.py",
        "0284_drop_storage_lifecycle.py",
        "0304_agentic_workflow_operations.py",
        "0305_workflow_automation_workspace.py",
        "0308_workflow_agent_tasks.py",
        "0325_stream_analytics_node.py",
        "0331_operational_ontology_graph.py",
        "0335_drop_resolution_thresholds.py",
        "0347_email_execution_targets.py",
        "0348_code_only_operation_kind.py",
        "0349_enrichment_node_types.py",
        "0352_operation_review_event_kinds.py",
        "0353_pipeline_run_awaiting_approval_status.py",
        "0355_operations_workspace_kind.py",
        "0356_two_entity_type_layers.py",
        "0366_ontology_workspace_kind.py",
        "0383_durable_conversation_agent_goals.py",
        "0384_agent_goal_completion_audit.py",
        "0386_drop_conversation_mode.py",
        "0391_project_branch_workspaces.py",
        "0392_project_branch_isolation_and_commits.py",
        "0393_branch_scoped_async_ontology_runs.py",
        "0394_branch_scoped_child_storage.py",
        "0397_repair_entity_doc_contribution_uniques.py",
        "0400_retire_automation_activation.py",
        "0401_retire_source_approval.py",
        "0402_asset_graph_execution_cancelled_status.py",
        "0407_geo_read_path_indexes.py",
        "0412_project_branch_run_lifecycle.py",
        "0415_app_workspace.py",
        "0425_operation_adapters.py",
        "0427_retire_operations_workspace.py",
        "0431_geofence_occupancies.py",
        "0434_operation_media_comparison.py",
        "0437_operation_resource_task.py",
        "0438_operational_map_event_branch_unique.py",
        "0441_operation_route_planning.py",
        "0443_agent_goal_background_wait.py",
        "0448_grant_tables_role_id.py",
        "0451_functions.py",
        "0453_spatial_entity_geometry_frames.py",
        "0462_observation_identity_correction_operation.py",
        "0475_audit_actor_snapshot.py",
        "0479_model_lifecycle.py",
        "0480_model_live_serving.py",
        "0481_model_workspace_kind.py",
        "0483_project_model_studio.py",
        "0484_model_studio_workspace.py",
        "0487_retire_model_workspaces.py",
        "0490_restore_model_workspace.py",
        "0491_external_provider_request_meter.py",
        "0495_model_serving_runtimes.py",
        "0497_model_runtime_catalog.py",
        "0512_geo_placement_no_location_history.py",
        "0537_chunked_relationship_bundles.py",
        "0546_property_index_recovery.py",
        "0556_branch_review_jobs.py",
        "0565_property_writeback_node_type.py",
        "0569_tenant_database_storage_meter.py",
        "0575_video_assets_workspaces.py",
        "0585_branch_revert_runs.py",
        "0586_branch_rebase_runs.py",
        "0597_quickbooks_writeback.py",
        "0617_connector_account_expired_status.py",
        "0660_self_hosted_model_runners.py",
        "0664_machine_telemetry_connector.py",
        "0666_video_annotations_node_type.py",
        "0667_drop_entity_type_strict_properties.py",
        "0668_connector_write_adapter.py",
        "0671_model_source_draft.py",
        "0677_model_train_node_type.py",
        "0833_m1_model_publications.py",
    }
)

# SQL files under backend/migrations/sql that no migration loads, with the
# reason. Every other file must be named by migration code, so this test can
# read whatever an upgrade executes.
SQL_FILES_NO_MIGRATION_LOADS: dict[str, str] = {
    "0818_tenant_admin_aggregates.template.sql": (
        "Superseded generator input; 0846_tenant_admin_aggregates.template.sql replaced it."
    ),
}
