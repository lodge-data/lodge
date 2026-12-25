"""Declarative table policies for project-branch isolation."""

from __future__ import annotations

from backend.core.project_branches.child_tables import (  # noqa: F401 -- re-exported
    BRANCH_SCOPED_PROJECT_CHILD_TABLES,
    MAIN_ONLY_PROJECT_CHILD_TABLES,
)
from backend.core.project_branches.merge_classes import (  # noqa: F401 -- re-exported
    BRANCH_HISTORY_TABLES,
    LAYERED_TABLES,
    MAIN_NAMESPACE_ID,
    MERGE_IN_PLACE_TABLES,
    RELABEL_AT_MERGE_TABLES,
    LayeredTable,
    MergeInPlaceTable,
)

MAIN_ONLY_PROJECT_TABLES: dict[str, str] = {
    "outbox_messages": "Delivery to external recipients is a project-wide Main side effect.",
    "outbox_senders": "The mailboxes that send Main's external delivery for the project.",
    "outbox_schedules": "One Main schedule governs external delivery for the project.",
    "app_templates": (
        "a project published as an app template: publishing reads the template's Main "
        "definitions and is refused inside a branch"
    ),
    "app_template_installs": (
        "the record of an app template install, which creates its definitions on Main and is "
        "refused inside a branch"
    ),
    "app_template_screenshots": (
        "an image on an app template's store listing, which belongs to the published Main "
        "template and is refused inside a branch"
    ),
    "asset_embed_tokens": "public capability token issued only from Main",
    "entity_tombstones": (
        "the ledger of why an issued entity id ended, written only by tombstone_entities in the "
        "transaction that deletes the row; an id is unique across branches, so a branch's "
        "discarded or purged copies record theirs here"
    ),
    "entity_resolution_pair_verdicts": (
        "scorer verdicts keyed by the model and the exact pair text, written by a Core "
        "insert-if-absent from every checkout's resolution runs; a verdict is a function of "
        "its content, and a branch's records carry their own ids, so branch and Main "
        "verdicts never answer for each other"
    ),
    "model_qualification_runs": (
        "system-admin certification jobs are bound to an approved Main provider, "
        "with actor, source evidence and worker access checked under Main scope"
    ),
    "asset_folders": (
        "the Library folder tree is a governance setting on Main; a branch copy of an "
        "asset stays in its logical asset's folder"
    ),
    "asset_folder_placements": (
        "each logical asset's single folder; written only by lodge_library_* functions on Main"
    ),
    "asset_shortcuts": "Library shortcuts live in the Main folder tree beside their folders",
    "geo_raster_overlays": (
        "published map overlay configuration; the geographic pane and public apps read the "
        "Main overlay set, written only through raster_overlays.upsert/delete on Main"
    ),
    "library_stars": "a person's own Library stars, kept per logical asset across branches",
    "library_recents": "a person's own recently opened Library items, per logical asset",
    "library_transfers": (
        "durable copy/download job ledger written only by signed admission functions and "
        "the system worker; a branch cannot fork a running job"
    ),
    "access_aggregate_jobs": (
        "exact-version shared benchmark approval/publication jobs are project control-plane state; "
        "their enqueue, cancellation and worker execution require Main"
    ),
    "connector_webhook_events": (
        "canonical signed provider receipts and delivery acknowledgements shared across "
        "branches; branch reinterpretations cannot fork or consume the external inbox"
    ),
    "connector_writeback_receipts": (
        "provider delivery ledger shared across branches so one accounting request key "
        "cannot cause duplicate external writes"
    ),
    "hive_raw_envelopes": (
        "canonical external sensor evidence; branches may reinterpret reality but cannot fork it"
    ),
    "machine_intake_sources": (
        "a machine telemetry connector's receive endpoint: gateway token hash, broker "
        "connection state and message counters; a branch cannot fork a live connection"
    ),
    "datatable_read_cursors": (
        "how far a live pipeline step has read a table's history; live pipelines run on "
        "Main and a per-branch cursor would re-apply or skip rows Main already consumed"
    ),
    "machine_raw_envelopes": (
        "canonical external plant messages; branches may reinterpret reality but cannot fork it"
    ),
    "operational_rule_dispatch_cursors": (
        "one dispatcher watermark per project; a branch runs no event sweep of "
        "its own and a per-branch cursor could rewind past what Main consumed"
    ),
    "access_requests": "authorization control plane",
    "access_change_sets": (
        "drafted access changes waiting for a person, applied and reverted as that person; "
        "authorization control plane written in Main scope"
    ),
    "access_personas": (
        "saved people an administrator views the project as; authorization control plane "
        "written in Main scope"
    ),
    "access_view_sessions": (
        "an administrator viewing the project as someone else, read only; authorization "
        "control plane written in Main scope"
    ),
    "access_view_events": "the audit of each view-as session; authorization control plane",
    "access_check_states": (
        "what each persona was accepted to open and the last persona check; authorization "
        "control plane written in Main scope"
    ),
    "oauth_grants": (
        "a person's approval of an external agent app for a project, with the access key it "
        "holds; authorization control plane written in Main scope"
    ),
    "public_app_publications": (
        "public capability link of an app, issued only from Main; a public app serves Main"
    ),
    "public_app_bundles": "immutable bundles a Main-only public app publication serves",
    "public_app_access_policies": (
        "who may read through a Main-only public or external app (anyone, or its signed-in users)"
    ),
    "principal_record_links": (
        "the record that represents a guest or user, read by linked-record grant rules; "
        "authorization control plane written in Main scope"
    ),
    "external_apps": "registered SDK app reading Main as a public viewer; issued only from Main",
    "broadcast_messages": "tenant-wide operator communications",
    "managed_pipeline_external_trigger_credentials": "live inbound credential",
    "managed_pipeline_external_trigger_deliveries": "live inbound delivery audit",
    "notification_subscriptions": "user notification preference",
    "ontology_property_facet_summary": (
        "precomputed property-facet cache, deliberately Main-only: a branch's edits are "
        "never reflected here, so the read path (facet_summary.py) never consults this "
        "table unless the caller is viewing Main"
    ),
    "pipeline_runs": "legacy ingestion runtime; managed-pipeline runs are branch scoped",
    "project_group_members": "project authorization control plane",
    "project_members": "project authorization control plane",
    "realtime_connections": "ephemeral collaboration control plane",
    "project_branches": "project branch control plane",
    "project_main_members": (
        "merge-by-membership control plane: which merged branches' rows count as Main"
    ),
    "project_main_compaction_runs": (
        "Main compaction control plane: folds a merged member's rows into base across "
        "the whole project, so the run belongs to Main rather than to any branch"
    ),
    "project_branch_readiness_log": (
        "branch readiness control plane: ids each statement changed in the tables "
        "readiness reads, in Main and every branch, pruned by age"
    ),
    "read_cache_changes": (
        "response-cache data version control plane: one row per project and transaction "
        "that changed any input of a cached read, in Main and every branch, compacted"
    ),
    "project_tenant_reassignment_runs": (
        "tenant ownership control plane; a move re-stamps every branch's rows in one "
        "pass, so the run that records it belongs to the project rather than to any "
        "one branch"
    ),
    "role_definitions": (
        "project authorization control plane; a branch must not be able to define "
        "a role or widen an existing one, and merging a branch must not be able to "
        "carry a capability change into Main"
    ),
    "self_serve_signups": (
        "pre-authentication mailbox capability and provisioning audit; its project "
        "link records the single Main project created after verification"
    ),
    "webhook_subscriptions": "live outbound subscription",
    "function_package_access_requests": "tenant package allowlist control plane",
    "model_compute_policies": (
        "tenant-admin compute budgets and allowlists govern Main and every branch"
    ),
    "model_inference_policies": (
        "tenant-admin serving budgets and allowlists govern Main and every branch"
    ),
    "model_runtime_preferences": (
        "tenant, project, and model runtime defaults are Main control-plane policy "
        "inherited by every branch"
    ),
    "entity_resolution_claim_coverage_generations": (
        "project-wide append-only claim invalidation generations are shared by Main and "
        "branches; branch-specific certificates carry the branch-owned coverage result"
    ),
}

# Main-only tables a branch may nonetheless UPDATE, for the single row that IS
# the checked-out branch, and only for the columns named here. ``git merge`` and
# ``git branch -d`` run from inside the branch, and requesting either flips
# ``status`` on exactly that row.
#
# The column allowlist is the security boundary, not a convenience: this row
# carries ``tenant_id`` and ``project_id``, so a row-level-only exemption would
# let anything running in branch scope move its own branch into another tenant
# or project. Lifecycle columns only. A future rename adds "name" here, in
# review, rather than widening the guard.
#
# The set is the whole branch lifecycle, not just ``status``: a merge finishes
# by stamping ``merged_at``/``merged_by``/``archived_at`` beside the status,
# and a delete stamps ``archived_at``. Allowlisting only ``status`` let a merge
# promote every committed resource and then fail on its own final bookkeeping
# write, rolling the entire merge back at 153/153. None of these columns can
# move a branch between tenants or projects, which is what the boundary exists
# to prevent. Staging all of a branch's changes writes the branch's own stage
# state (``modules/project_branches/stage_state``) instead of every change row.
# Identity resolution inside the branch records its active graph revision on
# the branch's own row, never on Main's project row.
SELF_WRITABLE_MAIN_ONLY_TABLES: dict[str, frozenset[str]] = {
    "project_branches": frozenset(
        {
            "status",
            "updated_at",
            "merged_at",
            "merged_by",
            "archived_at",
            "stage_epoch",
            "stage_watermark",
            "stage_all_at",
            "active_entity_graph_revision_id",
        }
    ),
}

# The conversation plane records how someone worked, not what the project
# contains. These tables carry ``project_branch_id`` so a turn can be replayed
# in the scope it ran under, but they are NOT owned by a branch. Treating them
# as branch-owned produced two failures:
#
#   - Merge and delete purge every table carrying that column, so finishing a
#     piece of work destroyed the conversation that produced it.
#   - Switching back to Main made an in-flight conversation vanish from the
#     sidebar, because a branch-scoped read cannot see it. An operator does
#     not stop being in a conversation because they changed branches, any
#     more than a terminal session ends when you run git switch.
#
# So these survive a purge and stay readable and mutable from every scope.
CONVERSATION_PLANE_TABLES: frozenset[str] = frozenset(
    {
        "conversations",
        "messages",
        "conversation_agent_goals",
        "conversation_workspace_tabs",
    }
)

# Tenant- and person-owned facts that are never branch-scoped. They keep a
# ``project_branch_id`` column only because rows written before this plane
# existed carry a label (``backend/scripts/relabel_unbranched_rows_to_main``
# returns them to Main). New rows are never stamped with the checkout, a
# ``ck_<table>_unbranched`` CHECK constraint refuses a label in the database,
# reads see every row from every scope, and a branch purge leaves them alone.
# ``tests/contracts/access/test_unbranched_plane_contract.py`` pins all four,
# and fails when a usage or metering table carries a branch label outside this
# plane.
UNBRANCHED_PLANE_TABLES: dict[str, str] = {
    "agent_input_requests": (
        "a decision card an agent put to a person: the person answers it from whatever they "
        "have checked out, and purging the branch the agent asked from must not delete it"
    ),
    "connector_login_requests": (
        "one person asking another to put a source on their own login: the teammate answers "
        "from whatever they have checked out, and purging a branch must not delete the ask"
    ),
    "notifications": (
        "a person's inbox and delivery log: read by recipient from every scope, and a purge "
        "of the branch the event fired on deleted it"
    ),
    "run_attention_dismissals": (
        "a person acknowledging a failing task: it names the checkout it was made in with its "
        "own checkout_branch_id, so the ambient branch label carries no meaning here"
    ),
    "usage_events": (
        "tenant metering: allowances and billing read it tenant-wide, so a branch label hid "
        "branch usage from both and the branch purge deleted it"
    ),
    "video_storyboards": (
        "scrub preview sheets derived from one exact file blob: the row is keyed by its file, "
        "which carries the branch, and a branch purge removes the packed blob with the file"
    ),
}

#: Tables whose branch column records no ownership: branch hooks never filter,
#: guard or purge them.
NOT_BRANCH_OWNED_TABLES: frozenset[str] = CONVERSATION_PLANE_TABLES | frozenset(
    UNBRANCHED_PLANE_TABLES
)

BRANCH_CONTROL_PROJECT_TABLES: dict[str, str] = {
    "ontology_studio_views": (
        "owner-only presentation preferences keyed to the selected branch, "
        "never ontology content or merge inputs"
    ),
    "project_branch_changes": "changes owned by one exact project branch",
    "project_branch_commit_entries": "commit entries owned through one exact project branch",
    "project_branch_commits": "commits owned by one exact project branch",
    "project_branch_merge_runs": "merge/delete jobs owned by one exact project branch",
    "project_branch_foreign_targets": (
        "Main rows one exact project branch wrote facts on without copying them, "
        "recorded by triggers and purged with the branch"
    ),
}

BRANCH_SCOPED_POLYMORPHIC_ASSET_TABLES = frozenset(
    {
        "asset_glossary_terms",
        "asset_health",
        "asset_versions",
        "data_quality_rules",
        "quality_runs",
        "user_asset_bookmarks",
    }
)

MAIN_ONLY_POLYMORPHIC_ASSET_TABLES: dict[str, str] = {
    "asset_permissions": "asset authorization control plane",
    "asset_share_links": "public capability token issued only from Main",
    "pipeline_run_outputs": "legacy Main-only pipeline runtime output",
    "tenant_share_agreements": "cross-tenant authorization control plane",
}

# Derived branch columns are accepted only when the schema contract proves their
# non-null UUID type and exact database-enforced relationship to the branch.
DERIVED_BRANCH_NAMESPACES: dict[str, str] = {
    "tabular_relationship_bundles": "branch_scope_id",
}

GLOBAL_BRANCH_UNIQUE_KEYS: dict[tuple[str, frozenset[str]], str] = {
    ("connector_login_requests", frozenset({"connector_id"})): (
        "Only one pending handoff may change the credentials on a physical connector."
    ),
    ("ontology_operation_runs", frozenset({"project_id", "proposed_by", "idempotency_key"})): (
        "Retry keys belong to one actor and project; a different branch changes the request "
        "digest and is rejected as a conflicting use of the same key."
    ),
    (
        "video_storyboards",
        frozenset({"file_id", "source_key"}),
    ): (
        "file ids are globally unique and a merge relabels the file in place; a storyboard "
        "is unbranched and belongs to exactly one file blob whatever branch reads it"
    ),
    (
        "workspace_thumbnails",
        frozenset({"workspace_kind", "workspace_id"}),
    ): (
        "workspace ids are globally unique and branch copies receive new ids; a "
        "workspace promoted under its own id takes its capture with it at merge"
    ),
    (
        "data_tables",
        frozenset({"pg_table_name"}),
    ): "physical Postgres relation names are globally allocated",
    (
        "ontology_operation_executions",
        frozenset({"operation_run_id"}),
    ): (
        "operation-run ids are globally unique across branch copies, and one durable "
        "execution must own each run regardless of its recorded checkout"
    ),
    (
        "ontology_operation_input_snapshots",
        frozenset({"operation_run_id"}),
    ): (
        "operation-run ids are globally unique across branch copies, and a run has "
        "exactly one exact input, which moves with the run when a merge relabels it"
    ),
    (
        "ontology_operation_type_revisions",
        frozenset({"operation_type_id", "revision"}),
    ): (
        "operation-type ids are globally unique and a branch-created type has its own "
        "id; a revision carries its type's label and is relabelled with it at merge, "
        "so one type's revision numbers never span two checkouts"
    ),
    (
        "model_versions",
        frozenset({"training_run_id"}),
    ): (
        "a globally unique immutable training run can produce exactly one model version, "
        "including when the run belongs to a project branch"
    ),
    (
        "model_run_telemetry_samples",
        frozenset({"provider_sample_id", "run_id"}),
    ): (
        "run ids are globally unique and provider sample ids are idempotency keys within "
        "that one immutable run"
    ),
    (
        "model_run_metrics",
        frozenset({"name", "run_id", "step"}),
    ): (
        "run ids are globally unique and a metric name and step identify one value within "
        "that one immutable run, so a retried batch replaces the value instead of duplicating it"
    ),
    (
        "model_dataset_links",
        frozenset({"datatable_id", "model_id", "role"}),
    ): (
        "model and table ids are globally unique and a branch-created model has its own id, "
        "so one declaration of a table in a role never spans two checkouts"
    ),
    (
        "ontology_property_provenance",
        frozenset(
            {
                "entity_tabular_contribution_id",
                "property_name",
                "target_kind",
            }
        ),
    ): (
        "entity_tabular_contribution_id is the globally unique physical id of a row in "
        "the branch-scoped contribution table; copy-on-write creates a new contribution "
        "id, so this natural key cannot collide across branch namespaces"
    ),
    (
        "network_graph_artifact_requests",
        frozenset({"dedupe_key", "scope_key"}),
    ): (
        "the enqueue path derives scope_key from the exact project_branch_id, using a "
        "single Main sentinel, so this request dedupe key explicitly carries the branch "
        "namespace even though the ORM row also stores it"
    ),
}
