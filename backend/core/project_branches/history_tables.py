"""Branch-scoped tables no merge promotes, each with why Main never needs its rows.

Every entry states why Main does not need the branch's rows for merged content
to look and behave on Main as it did on the branch: the rows are runtime state
of work that has finished, a cache Main rebuilds, a record of the branch's own
session, or configuration Main decides for itself. A table whose rows a Main
reader needs belongs in ``RELABEL_AT_MERGE_TABLES`` or ``LAYERED_TABLES``
instead, together with the merge code that carries it.
``tests/contracts/access/test_merge_in_place_tables_contract.py`` fails when a
branch-scoped table has no class or a history table has no reason here.

``REBUILT_ON_MAIN`` names the entries Main recomputes from promoted content on
first use: nothing is lost, but the first use on Main pays for it again.
"""

from __future__ import annotations

_WEB_CORPUS = (
    "a web corpus's crawl content and state: every writer is an operator script that runs "
    "on Main, so no branch holds rows (promote with the corpus if branch crawling ships)"
)
_RESOLUTION_RUNTIME = "{what}; Main's next resolution run recomputes it from Main's own claims"
_SERVING = (
    "{what}: releasing and deploying a model is Main's own decision; readiness refuses a "
    "live branch deployment and promoted configuration naming one"
)

BRANCH_HISTORY_REASONS: dict[str, str] = {
    "source_writebacks": (
        "audit of attempts made on this branch. Merging cannot authorize or replay an "
        "external write. Main records its own attempts against current source values."
    ),
    # Agent, collaboration and workspace session state.
    "agent_search_explorations": "search telemetry of the branch's agent sessions",
    "app_ide_sessions": (
        "a time-limited editor lease; content is saved into app_workspaces or model source, which "
        "is promoted"
    ),
    "asset_collections": "saved Library filter views of the branch, not content of any asset",
    "asset_comments": (
        "comments are written on Main from every branch (person-owned), so no branch holds rows"
    ),
    "collab_documents": (
        "the branch's realtime editor cache of its own rows; the merge fences Main's cache of "
        "every row it writes (realtime/collab_fence.py)"
    ),
    "file_upload_sessions": (
        "in-flight chunked upload staging of the branch; the finished upload is a files row, "
        "which is promoted; connector cleanup owners survive purge until the retention sweep"
    ),
    "summary_projection_partitions": (
        "per-value slices of the branch's own durable projection cache; rebuilt from the "
        "branch's rows with the snapshot they split, never promoted, and collected with it"
    ),
    "summary_projection_snapshots": (
        "the branch's own durable cache of a derived projection; it is rebuilt from the branch's "
        "rows, never promoted, and collected with its shape when the branch is no longer active"
    ),
    "entity_brief_snapshots": (
        "the branch's completed card refreshes; derived from its own entity rows, "
        "rebuilt rather than promoted, and removed when the branch is deleted"
    ),
    "workspace_snapshots": (
        "UI layout of the branch's workspace tabs; the workspace content itself is promoted"
    ),
    # Datatable runtime.
    "data_table_identity_file_indexes": (
        "a lookup cache of source files; Main's next incremental run rebuilds it from the "
        "promoted files"
    ),
    "data_table_restore_runs": (
        "restore job log; the restored transaction is promoted with the table"
    ),
    # Audit, events and notifications.
    "domain_events": (
        "the branch's event stream; relabelling would replay webhooks and sensors on Main, and "
        "the merge writes its own asset.branch_merged events"
    ),
    "operation_progress": (
        "live progress of a run while it executes; a promoted run carries its final state"
    ),
    "operational_map_events": (
        "live-map invalidation outbox for the branch's viewers; Main's viewers refetch Main"
    ),
    # Engineering verification.
    "engineering_verification_refresh_states": (
        "a refresh cursor; Main's scheduler recomputes any promoted run without one"
    ),
    # Identity resolution runtime.
    "entity_embedding_reconcile_runs": (
        "embedding job records; the embeddings themselves are layered and merge"
    ),
    "entity_resolution_checkpoints": _RESOLUTION_RUNTIME.format(
        what="content-addressed restart artifacts of a branch run"
    ),
    "entity_resolution_claim_coverage_certificates": _RESOLUTION_RUNTIME.format(
        what="coverage of the branch's visible claim set, which is not Main's"
    ),
    "entity_resolution_run_leases": "a lease held only while a run is active; merge requires none",
    # Function, pipeline and task runtime.
    "function_run_manifests": "execution manifests no reader consumes once a run node finished",
    "workflow_agent_task_run_manifests": (
        "execution manifests no reader consumes once a run node finished"
    ),
    "managed_pipeline_writeback_effects": (
        "external writes approved on the branch; promoting them would send them from Main"
    ),
    "managed_provider_evidence": "no writer or reader remains",
    # Geo, spatial and operational runtime.
    "geo_space_time_search_runs": "ephemeral query results polled by id",
    "geofence_occupancies": "written only by Main's occupancy sweep; no branch holds rows",
    "operational_rule_firings": (
        "written only by Main's rule sweep; a promoted rule starts on Main with no firings"
    ),
    "spatial_observation_evidence": (
        "read only while a run completes; its audit is saved in the promoted run's result"
    ),
    # Serving.
    "model_deployment_telemetry_samples": _SERVING.format(what="telemetry of branch deployments"),
    "model_deployments": _SERVING.format(what="branch deployments"),
    "model_bundle_jobs": (
        "job ledger of bundle registrations and draft builds; their versions are promoted"
    ),
    "model_inference_requests": _SERVING.format(
        what="requests made in the branch, to its own or an inherited Main deployment"
    ),
    "model_releases": _SERVING.format(what="branch releases"),
    "platform_model_bindings": _SERVING.format(what="bindings to branch deployments"),
    # Network and ontology authoring runtime.
    "function_preview_runs": (
        "branch-specific dry-run inputs and results; Main runs its own function preview"
    ),
    "network_graph_artifact_requests": "artifact build job ledger and cache hints",
    "ontology_extraction_batch_documents": (
        "resume ledger of an extraction batch; merge requires no batch running"
    ),
    "ontology_extraction_batches": (
        "resume ledger of an extraction batch; merge requires no batch running"
    ),
    "ontology_operation_executions": (
        "worker leases of operation runs; only finished runs are promoted"
    ),
    "ontology_snapshots": "manual captures of the branch's type library, never restored",
    "ontology_source_watchers": "no production writer or reader",
    "ontology_type_embeddings": (
        "a cache keyed on each type's rendering; Main embeds promoted types on first use"
    ),
    "ontology_vocabulary_decisions": (
        "written once and never read; the decisions' effects (aliases, dismissals) are promoted"
    ),
    # Tabular mapping runtime.
    "tabular_materialization_run_relationship_observations": (
        "run scratch keyed to its run; checkpoint retry refuses scratch of another owner"
    ),
    "tabular_ontology_mapping_purge_runs": (
        "purge previews and job log; a purge's effect is on the promoted mapping"
    ),
    "tabular_ontology_profiles": (
        "a profile cache of a table snapshot; Main rebuilds it when missing or stale"
    ),
    "tabular_ontology_proposals": (
        "the proposal a mapping was approved from; the promoted mapping carries its config"
    ),
    "transform_approval_proposals": (
        "the approval trail; its effect (the published version) is promoted with the transform"
    ),
    # Web corpora.
    "web_corpus_campaign_profiles": _WEB_CORPUS,
    "web_corpus_classifications": _WEB_CORPUS,
    "web_corpus_data_tables": _WEB_CORPUS,
    "web_corpus_documents": _WEB_CORPUS,
    "web_corpus_seeds": _WEB_CORPUS,
    "web_crawl_fetches": _WEB_CORPUS,
    "web_crawl_host_policies": _WEB_CORPUS,
    "web_crawl_links": _WEB_CORPUS,
    "web_crawl_runs": _WEB_CORPUS,
    "web_crawl_urls": _WEB_CORPUS,
}

REBUILT_ON_MAIN: frozenset[str] = frozenset(
    {
        "data_table_identity_file_indexes",
        "engineering_verification_refresh_states",
        "entity_resolution_checkpoints",
        "entity_resolution_claim_coverage_certificates",
        "ontology_type_embeddings",
        "tabular_ontology_profiles",
    }
)

__all__ = ["BRANCH_HISTORY_REASONS", "REBUILT_ON_MAIN"]
