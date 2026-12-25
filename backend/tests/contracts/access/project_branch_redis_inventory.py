"""Reviewed Redis key-builder ownership inventory for branch isolation tests."""

BRANCH_OWNED_BUILDERS = {
    ("backend/core/connectors/jobs/dispatch.py", "connector_lock_key"),
    ("backend/core/wopi/locks.py", "_key"),
    ("backend/modules/app_workspaces/preview_requests.py", "_key"),
    ("backend/modules/app_workspaces/runtime_diagnostics.py", "_key"),
    ("backend/modules/app_workspaces/runtime_timings.py", "_key"),
    ("backend/modules/ontology/property_values/merge_proposal_cache.py", "_entry_key"),
    ("backend/modules/ontology/property_values/merge_proposal_cache.py", "_guard_key"),
    ("backend/modules/ontology/timeseries/summary_projection.py", "_refresh_lock_key"),
    ("backend/modules/ontology/timeseries/summary_page_cache.py", "_key"),
    ("backend/modules/ontology/timeseries/summary_result_cache.py", "_key"),
    ("backend/modules/ontology/timeseries/summary_slice_cache.py", "_key"),
    ("backend/modules/ontology/timeseries/summary_subset_proof.py", "_key"),
    (
        "backend/modules/managed_pipelines/dispatch/trigger_helpers.py",
        "_stream_definition_dispatch_lock_key",
    ),
    ("backend/modules/presence/service.py", "_key"),
}

REVIEWED_GLOBAL_BUILDERS = {
    ("backend/api/network/basemap.py", "_tile_cache_key"),
    ("backend/api/network/tiles3d.py", "_cache_key"),
    ("backend/api/network/tiles3d.py", "_memory_key"),
    ("backend/api/research/run_manager.py", "_active_key"),
    ("backend/api/research/run_manager.py", "_cancel_key"),
    ("backend/api/research/run_manager.py", "_stream_key"),
    ("backend/api/research/run_manager.py", "_user_key"),
    ("backend/core/agent/approvals.py", "_conversation_key"),
    ("backend/core/agent/approvals.py", "_decision_key"),
    ("backend/core/agent/approvals.py", "_listener_key"),
    ("backend/core/agent/approvals.py", "_outcome_key"),
    ("backend/core/agent/approvals.py", "_pending_key"),
    ("backend/core/agent/steering.py", "_active_key"),
    ("backend/core/agent/steering.py", "_queue_key"),
    ("backend/core/connectors/jobs/dispatch.py", "connector_dead_letter_messages_key"),
    ("backend/core/jobs/cancel_flag.py", "_flag_key"),
    ("backend/core/jobs/cancel_flag.py", "_run_flag_key"),
    ("backend/core/ops/runner.py", "_cancel_key"),
    # The public matcher's per-address run limit: no tenant, project or branch.
    ("backend/api/public_list_match.py", "_limit_key"),
    # The restricted projection key hashes the admitted proof, request,
    # visible sources, and field permissions; the proof includes its scope.
    ("backend/api/ontology/restricted_projection_cache.py", "_key"),
    # Worker capacity and refresh-window progress coordinate the fleet.
    ("backend/core/ops/worker_capacity_signal.py", "capacity_key"),
    ("backend/modules/ontology/read_cache/refresh_rotation.py", "_rotation_key"),
    ("backend/modules/ontology/read_cache/refresh_rotation.py", "_completed_key"),
    # Integrity proofs encode tenant, project, branch, and the fenced input version.
    ("backend/modules/ontology/timeseries/summary_integrity.py", "key"),
    ("backend/modules/ontology/timeseries/summary_integrity.py", "lease_key"),
    # Registry metadata stays globally discoverable; its stable id hashes
    # tenant, project, branch, and the complete registered request shape.
    ("backend/modules/ontology/timeseries/summary_projection.py", "_descriptor_key"),
    ("backend/modules/ontology/timeseries/summary_window_projection.py", "_descriptor_key"),
    ("backend/modules/ontology/timeseries/summary_refresh_queue.py", "queue_key"),
    ("backend/modules/ontology/timeseries/summary_refresh_queue.py", "promotion_key"),
    # The shape's verified revision and refresh backoff share the registry's
    # shape id, which already names the tenant, project and branch.
    ("backend/modules/ontology/timeseries/summary_refresh_state.py", "_verified_key"),
    ("backend/modules/ontology/timeseries/summary_refresh_state.py", "_failure_key"),
    # Stored entity reads: the entry key is a digest of the request identity, which
    # names the project, tenant and selected branch.
    ("backend/modules/ontology/read_cache/store.py", "_entry_key"),
    # The entry's spec, its refresh backoff and its refresh lease are keyed by the same
    # identity (or by project and branch for the lease).
    ("backend/modules/ontology/read_cache/store.py", "_spec_key"),
    ("backend/modules/ontology/read_cache/store.py", "_failure_key"),
    ("backend/modules/ontology/read_cache/store.py", "_lease_key"),
    # A hosted app's per-viewer read spec is keyed by the read's identity (tenant,
    # project, Main, publication, principal), and its recency index by publication:
    # hosted-app reads always run on Main.
    ("backend/api/public_apps/viewer_read_specs.py", "_spec_key"),
    ("backend/api/public_apps/viewer_read_specs.py", "_recent_key"),
    ("backend/core/sandbox/egress.py", "_allow_key"),
    ("backend/modules/api_keys/rate_limit.py", "_bucket_key"),
    # Rollout admission coordinates the worker fleet rather than project state.
    ("backend/core/ops/queue_admission.py", "pause_key"),
    ("backend/core/ops/queue_admission.py", "admitted_key"),
    # The published worker release and each queue's running-slot set coordinate
    # the worker fleet, not project state.
    ("backend/core/ops/worker_release.py", "marker_key"),
    ("backend/workers/fair_admission.py", "key"),
    # A deploy-shutdown marker names one pipeline run by its own row id, which no
    # branch inherits. The process shutdown hook writes it with no branch selected,
    # so a branch-scoped key would hide it from the advance that consumes it.
    ("backend/modules/managed_pipelines/runs/handoff.py", "_marker_key"),
    # Each offer coordinates one globally unique pipeline run, not an inherited
    # definition; relabeling a run at merge retains the same outstanding offer.
    ("backend/workers/pipeline_offers.py", "offer_key"),
}


__all__ = ["BRANCH_OWNED_BUILDERS", "REVIEWED_GLOBAL_BUILDERS"]
