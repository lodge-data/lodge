"""Branch policies of project child tables: rows addressed through a parent row.

A child table has no ``project_id`` of its own. Its branch policy follows its
parent: Main-only children belong to a Main-only parent, branch-scoped children
to a parent that carries the exact branch namespace.
"""

from __future__ import annotations

MAIN_ONLY_PROJECT_CHILD_TABLES: dict[str, str] = {
    "library_transfer_entries": "Items of a Library transfer, a job a branch cannot fork.",
    "app_template_versions": (
        "an immutable published version of a Main-only app template, written only by "
        "publishing, which is refused inside a branch"
    ),
    "publication_evidence_documents": (
        "documents a Main-only public app releases to its viewers as evidence"
    ),
    "publication_source_projects": (
        "other projects a Main-only public app asks to read, and each source project's decision"
    ),
    "public_embed_telemetry": "telemetry of a Main-only public embed token",
    "public_app_badges": (
        "the Built with Lodge badge and referral code of a Main-only hosted app; written "
        "only by publishing and its settings, which are refused inside a branch"
    ),
    "public_app_type_reads": (
        "the ontology types a Main-only public app's visitors read, refreshed from its reads"
    ),
    "tenant_domain_landings": (
        "which Main-only hosted app a tenant custom domain opens; tenant configuration "
        "written outside any branch"
    ),
    "guest_sign_in_links": (
        "single-use sign-in credentials for one hosted app; authentication state cannot "
        "differ between a branch and Main"
    ),
    "guest_sessions": (
        "a guest's session credential for one hosted app; authentication state cannot "
        "differ between a branch and Main"
    ),
    "guest_app_grants": (
        "which Main-only hosted apps a guest may sign in to; authorization cannot differ "
        "between a branch and Main"
    ),
    "project_branch_readiness": (
        "the last passing merge readiness of one project branch, keyed by the branch and "
        "deleted with it"
    ),
    "project_main_member_layers": ("marks a Main member as a layered merge's; merge control plane"),
    "project_main_compaction_cursors": (
        "merge-by-membership compaction progress for a Main member branch"
    ),
    # Already declared Main-only as a polymorphic ASSET table below. It appears
    # here as well now that grants reference `role_definitions`, which carries a
    # `project_id` for per-engagement roles -- so the table reaches `projects` by
    # a second path. Same policy either way: an asset grant is authorization, and
    # authorization must not differ between a branch and Main.
    "asset_permissions": "asset authorization control plane",
    "document_consents": "compliance authorization record inherited from Main",
    "entity_graph_effective_memberships": (
        "derived identity-resolution membership cache rebuilt from Main-owned graph state"
    ),
    "entity_graph_effective_membership_completions": (
        "completion certificates for the Main-owned derived identity-resolution cache"
    ),
    "entity_graph_revision_elections": (
        "recorded survivor elections written by revision activation; the rows follow "
        "their revision, which carries the branch scope, and are never written by "
        "branch application code"
    ),
    "oauth_refresh_tokens": "rotation chain of a Main-only OAuth grant",
    "pipeline_audit": "legacy Main-only pipeline runtime audit",
    "pipeline_run_outputs": "legacy Main-only pipeline runtime output",
    "tenant_role_grants": (
        "tenant authorization control plane; administrative authority is granted "
        "once for the tenant and must not differ between a branch and Main"
    ),
    "sms_opt_outs": (
        "recipient consent ledger reported by the SMS provider; a STOP applies to the "
        "sender everywhere and must not differ between a branch and Main"
    ),
}

# Child runtime state whose parent carries the exact branch namespace. These
# tables intentionally do not duplicate ``project_branch_id``: every row is
# addressed by a parent id, and that parent is itself branch-owned.
# Child access must constrain that parent id and validate the parent's branch
# scope; treating these as Main-only would incorrectly reject branch work.
BRANCH_SCOPED_PROJECT_CHILD_TABLES: dict[str, str] = {
    "computed_value_inputs": (
        "what a computed property value's producing run read inherits tenant, project and "
        "branch from that exact operation or pipeline run; rows are written in the run's "
        "transaction, cascade with it, and are read only through a provenance row that "
        "names the run, keyed by the input's logical entity id"
    ),
    "asset_edge_snapshots": (
        "source snapshot pins inherit tenant and branch from their exact lineage edge; "
        "pins are written in the edge's scope, read only through the edge, cascade "
        "with it, and follow it when a branch merge relabels the edge in place"
    ),
    "entity_timeseries_cache_generations": (
        "mutation generations inherit tenant, project and branch from their exact "
        "entity and mapping owners; generation readers join both owners and verify "
        "their shared tenant, project and selected branch before locking"
    ),
    "entity_timeseries_cache_reuse": (
        "cache reuse certificates inherit tenant, project and branch from the exact "
        "source reference; publication must validate the auditing materialization run "
        "against that same scope, and readers retain scoped source selection"
    ),
    "tabular_output_repair_backups": (
        "repair before-images inherit tenant, project and branch from the exact "
        "materialization run; repair and restore validate parent and root scope"
    ),
    "entity_timeseries_cache": (
        "cached observations inherit tenant, project and branch from their exact "
        "legacy ref or normalized source ref; cache reads follow scoped source selection"
    ),
    "entity_timeseries_source_cache": (
        "source-oriented cache rows inherit project and branch scope from their exact "
        "normalized source ref"
    ),
    "tabular_property_index_work_entities": (
        "certified index entity IDs inherit tenant, project and branch through their "
        "materialization parent; every read and recovery selects that exact parent"
    ),
    "data_table_identity_file_positions": (
        "physical positions inherit table, tenant, project and branch scope "
        "from certified file coverage"
    ),
    "tabular_materialization_join_preparation_cursors": (
        "join preparation cursor belongs to its branch-scoped materialization run"
    ),
    "tabular_materialization_preparation_cursors": (
        "preparation cursor belongs to its branch-scoped tabular materialization run"
    ),
    "tabular_materialization_prepared_rows": (
        "prepared row scratch belongs to its branch-scoped materialization run"
    ),
    "tabular_materialization_prepared_join_matches": (
        "prepared join matches inherit branch scope through their materialization run"
    ),
    "tabular_materialization_run_cursors": (
        "cursor belongs to its branch-scoped tabular materialization run"
    ),
    "tabular_materialization_run_deferred_edges": (
        "deferred edge scratch belongs to its branch-scoped materialization run"
    ),
    "tabular_materialization_run_entities": (
        "entity scratch belongs to its branch-scoped materialization run"
    ),
    "tabular_materialization_run_keys": (
        "key scratch belongs to its branch-scoped materialization run"
    ),
}
