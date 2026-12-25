"""What a project-branch merge does with each branch-scoped table.

Every table that carries ``project_branch_id`` (or a derived namespace such as
``branch_scope_id``) and is not conversation plane belongs to exactly one class
(docs/architecture/project-branch-layered-main.md); ``tests/contracts/access/
test_merge_in_place_tables_contract.py`` enforces it against model metadata.

- ``LAYERED_TABLES``: graph rows whose accepted branch rows become Main by
  membership, without a rewrite (copy-on-write facts are rebased onto their
  Main row).
- ``RELABEL_AT_MERGE_TABLES``: resources promoted per committed change, their
  physically attached children, and rows promoted because a promoted row
  references them. Bounded by the number of changes, so they keep a relabel.
  The exceptions are promoted whole because nothing in a commit can name them:
  the property vocabulary, bounded by the branch's vocabulary, and the
  branch's settled identity-resolution review (decisions and the runs,
  candidates and merge history behind them), bounded by that review and
  carried in batches of decisions so no statement grows with it.
- ``BRANCH_HISTORY_TABLES``: rows no merge promotes, each with the reason Main
  never needs them (``project_branch_history_tables``). They stay with the
  branch and are removed by its purge.

The classification describes the current merge code; a table moves class only
together with the merge path that promotes it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from backend.core.project_branches.history_tables import BRANCH_HISTORY_REASONS


@dataclass(frozen=True)
class LayeredTable:
    """A graph table whose accepted branch rows become Main.

    ``promotion_targets`` are the columns whose target decides whether a row is
    promoted (``id`` means the row is itself a committed resource).
    ``target_fks`` maps each column that references another branch-scoped row
    to the table it references; copy-on-write and residual eviction follow
    these. ``unique_keys`` are the natural keys that, together with the branch
    label, form a unique key; a Main insert on such a key must adopt the member
    row instead of creating a twin. ``namespace_column`` is a derived label
    column that changes together with ``project_branch_id``.
    """

    promotion_targets: tuple[str, ...]
    target_fks: dict[str, str] = field(default_factory=dict)
    unique_keys: tuple[tuple[str, ...], ...] = ()
    namespace_column: str | None = None


MergeInPlaceTable = LayeredTable

_PROJECTION = {"projection_run_id": "ontology_projection_runs"}
_MATERIALIZATION = {"source_materialization_id": "asset_materializations"}
_CONTRIBUTION_KEY = (
    "tenant_id",
    "project_id",
    "source_asset_kind",
    "source_asset_id",
    "write_scope",
    "contribution_key",
)

LAYERED_TABLES: dict[str, LayeredTable] = {
    "entities": LayeredTable(
        promotion_targets=("id",),
        target_fks={**_PROJECTION, **_MATERIALIZATION},
    ),
    "entity_relationships": LayeredTable(
        promotion_targets=("id",),
        target_fks={
            "from_entity_id": "entities",
            "to_entity_id": "entities",
            **_PROJECTION,
            **_MATERIALIZATION,
        },
    ),
    "entity_profiles": LayeredTable(
        promotion_targets=("entity_id",),
        target_fks={"entity_id": "entities", **_PROJECTION},
        unique_keys=(("tenant_id", "project_id", "entity_id"),),
    ),
    "ontology_entity_contributions": LayeredTable(
        promotion_targets=("canonical_entity_id",),
        target_fks={"canonical_entity_id": "entities", **_PROJECTION, **_MATERIALIZATION},
        unique_keys=(_CONTRIBUTION_KEY,),
    ),
    "entity_document_contributions": LayeredTable(
        promotion_targets=("entity_id", "relationship_id"),
        target_fks={
            "entity_id": "entities",
            "relationship_id": "entity_relationships",
            "document_id": "documents",
            **_PROJECTION,
            **_MATERIALIZATION,
        },
        unique_keys=(
            ("tenant_id", "document_id", "relationship_id"),
            ("tenant_id", "document_id", "entity_id"),
        ),
    ),
    "ontology_property_provenance": LayeredTable(
        promotion_targets=("entity_id", "relationship_id"),
        target_fks={
            "entity_id": "entities",
            "relationship_id": "entity_relationships",
            "entity_tabular_contribution_id": "entity_tabular_contributions",
            "entity_document_contribution_id": "entity_document_contributions",
            "mapping_id": "tabular_ontology_mappings",
            "materialization_run_id": "tabular_ontology_materialization_runs",
            "source_transaction_id": "data_table_transactions",
            "document_id": "documents",
            "document_chunk_id": "document_chunks",
            **_PROJECTION,
        },
    ),
    "ontology_relationship_contributions": LayeredTable(
        promotion_targets=("relationship_id",),
        target_fks={
            "relationship_id": "entity_relationships",
            "from_entity_id": "entities",
            "to_entity_id": "entities",
            **_PROJECTION,
            **_MATERIALIZATION,
        },
        unique_keys=(_CONTRIBUTION_KEY,),
    ),
    "ontology_object_states": LayeredTable(
        promotion_targets=("entity_id",),
        target_fks={
            "entity_id": "entities",
            "updated_by_operation_run_id": "ontology_operation_runs",
        },
        unique_keys=(("tenant_id", "entity_id"),),
    ),
    "entity_embeddings": LayeredTable(
        promotion_targets=("entity_id",),
        target_fks={
            "entity_id": "entities",
            "inference_request_id": "model_inference_requests",
        },
        unique_keys=(("entity_id", "model_version"),),
    ),
    "entity_identifier_claims": LayeredTable(
        promotion_targets=("entity_id",),
        target_fks={
            "entity_id": "entities",
            "ontology_entity_contribution_id": "ontology_entity_contributions",
            "entity_tabular_contribution_id": "entity_tabular_contributions",
            **_PROJECTION,
            **_MATERIALIZATION,
        },
    ),
    "ontology_property_values": LayeredTable(
        promotion_targets=("entity_id", "relationship_id"),
        target_fks={"entity_id": "entities", "relationship_id": "entity_relationships"},
        unique_keys=(("entity_id", "property_name"), ("relationship_id", "property_name")),
    ),
    "entity_geo_positions": LayeredTable(
        promotion_targets=("entity_id",),
        target_fks={"entity_id": "entities"},
        unique_keys=(("entity_id",),),
    ),
    "entity_tabular_contributions": LayeredTable(
        promotion_targets=("entity_id", "relationship_id"),
        target_fks={
            "entity_id": "entities",
            "relationship_id": "entity_relationships",
            "mapping_id": "tabular_ontology_mappings",
            "materialization_run_id": "tabular_ontology_materialization_runs",
            "datatable_id": "data_tables",
            "source_transaction_id": "data_table_transactions",
            **_PROJECTION,
            **_MATERIALIZATION,
        },
    ),
    "entity_timeseries_property_refs": LayeredTable(
        promotion_targets=("entity_id",),
        target_fks={
            "entity_id": "entities",
            "mapping_id": "tabular_ontology_mappings",
            "materialization_run_id": "tabular_ontology_materialization_runs",
            "datatable_id": "data_tables",
        },
        unique_keys=(("entity_id", "property_name", "mapping_id", "identity_filter_key"),),
    ),
    "entity_timeseries_observations": LayeredTable(
        promotion_targets=("entity_id",),
        target_fks={"entity_id": "entities"},
        unique_keys=(("entity_id", "property_name", "deduplication_key"),),
    ),
    "tabular_relationship_assertions": LayeredTable(
        promotion_targets=("relationship_id", "entity_tabular_contribution_id"),
        target_fks={
            "relationship_id": "entity_relationships",
            "entity_tabular_contribution_id": "entity_tabular_contributions",
        },
        unique_keys=(("assertion_id",),),
        namespace_column="branch_scope_id",
    ),
    "tabular_relationship_bundles": LayeredTable(
        promotion_targets=("mapping_id",),
        target_fks={"mapping_id": "tabular_ontology_mappings"},
        unique_keys=(("mapping_id", "row_key", "chunk_ordinal"), ("bundle_id",)),
        namespace_column="branch_scope_id",
    ),
    # Normalized time-series publications are promoted per mapping: a complete
    # branch snapshot replaces Main's (merge_layered_timeseries.py).
    "entity_timeseries_source_refs": LayeredTable(
        promotion_targets=("mapping_id", "entity_id"),
        target_fks={
            "entity_id": "entities",
            "mapping_id": "tabular_ontology_mappings",
            "datatable_id": "data_tables",
        },
        unique_keys=(("entity_id", "mapping_id", "identity_filter_key"),),
    ),
    "entity_timeseries_property_definitions": LayeredTable(
        promotion_targets=("mapping_id",),
        target_fks={"mapping_id": "tabular_ontology_mappings"},
        unique_keys=(("mapping_id", "definition_fingerprint", "property_name"),),
    ),
    "entity_timeseries_source_ref_coverage": LayeredTable(
        promotion_targets=("mapping_id",),
        target_fks={
            "mapping_id": "tabular_ontology_mappings",
            "materialization_run_id": "tabular_ontology_materialization_runs",
        },
        unique_keys=(("mapping_id",),),
    ),
    # Lineage: edges and current units address their asset polymorphically by
    # (kind, id), so their promotion targets have no single target table.
    "asset_edges": LayeredTable(
        promotion_targets=("downstream_id", "upstream_id"),
        unique_keys=(
            (
                "tenant_id",
                "upstream_kind",
                "upstream_id",
                "downstream_kind",
                "downstream_id",
                "edge_type",
                "locator",
                "downstream_locator",
            ),
        ),
    ),
    "asset_unit_provenance": LayeredTable(
        promotion_targets=("asset_id",),
        target_fks={"operation_id": "asset_provenance_operations", "edge_id": "asset_edges"},
        unique_keys=(("tenant_id", "asset_kind", "asset_id", "unit_key"),),
    ),
}

#: The value a ``namespace_column`` holds on an unlabelled (Main) row; a branch
#: row holds its ``project_branch_id``.
MAIN_NAMESPACE_ID = uuid.UUID(int=0)

# The first tables merged by membership. The merge keeps a unique key led by
# the target in place here (``merge_layered_plan``), and the adoption triggers
# of migration 0602 treat every member as Main in them. A Main-owned row is
# fingerprinted with a NULL label, so the label a member row still carries
# never changes a fingerprint (docs/architecture/project-branch-layered-main.md, I4).
MERGE_IN_PLACE_TABLES: dict[str, LayeredTable] = {
    table: LAYERED_TABLES[table]
    for table in (
        "ontology_property_values",
        "entity_timeseries_property_refs",
        "entity_tabular_contributions",
        "tabular_relationship_assertions",
        "tabular_relationship_bundles",
    )
}

_PER_CHANGE = "committed resource promoted per change (merge_resources.promote_change)"
_DATATABLE_CHILD = "child of a promoted datatable (merge_children, merge_resources)"
_PIPELINE_CHILD = "child of a promoted automation graph (merge_resources)"
_ASSET_CHILD = "polymorphic child of a promoted asset (merge_children)"
_AUTHORED = "authored resource promoted per change (merge_authored)"
_SITE_MODEL_CHILD = "child of a promoted site model (merge_authored)"
_MODEL_LINEAGE = "trained lineage of a promoted model (merge_model_versions)"

RELABEL_AT_MERGE_TABLES: dict[str, str] = {
    **{
        table: _PER_CHANGE
        for table in (
            "app_workspaces",
            "connector_configs",
            "data_tables",
            "document_workspaces",
            "documents",
            "entity_type_definitions",
            "files",
            "glossary_terms",
            "managed_pipeline_definitions",
            "model_assets",
            "network_graph_projections",
            "network_mappings",
            "network_workspaces",
            "ontology_operation_type_definitions",
            "ontology_workspaces",
            "published_datasets",
            "relationship_type_definitions",
            "reports",
            "spreadsheet_workspaces",
            "tabular_ontology_mappings",
            "transforms",
            "video_workspaces",
            "videos",
            "web_corpora",
            "workflow_agent_tasks",
        )
    },
    **{
        table: _AUTHORED
        for table in ("functions", "ontology_schemas", "operational_rules", "site_model_versions")
    },
    "site_model_entity_geometries": _SITE_MODEL_CHILD,
    "spatial_frame_transforms": _SITE_MODEL_CHILD,
    "spatial_frame_transform_reviews": "review of a promoted frame transform (merge_authored)",
    "workspace_thumbnails": ("capture of a workspace promoted under its own id (merge_children)"),
    **dict.fromkeys(
        (
            "model_card_revisions",
            "model_dataset_links",
            "model_run_metrics",
            "model_run_telemetry_samples",
            "model_runs",
            "model_versions",
        ),
        _MODEL_LINEAGE,
    ),
    "ontology_property_definitions": (
        "project vocabulary promoted whole, adopting Main names (merge_vocabulary)"
    ),
    **{
        table: _DATATABLE_CHILD
        for table in (
            "data_table_branches",
            "data_table_checkouts",
            "data_table_files",
            "data_table_stats",
            "data_table_transactions",
            "datatable_schema_snapshots",
        )
    },
    **{
        table: _PIPELINE_CHILD
        for table in (
            "managed_pipeline_definition_versions",
            "managed_pipeline_nodes",
            "managed_pipeline_triggers",
        )
    },
    **{
        table: _ASSET_CHILD
        for table in (
            "asset_glossary_terms",
            "asset_health",
            "asset_versions",
            "data_quality_rules",
            "quality_runs",
            "user_asset_bookmarks",
        )
    },
    "document_chunks": "child of a promoted document (merge_children)",
    "document_elements": "child of a promoted document (merge_children)",
    "connector_stream_states": "child of a promoted connector (merge_children)",
    "connector_sync_previews": "child of a promoted connector (merge_children)",
    "network_workspace_entities": "child of a promoted network workspace (merge_children)",
    "transform_tests": "child of a promoted transform (merge_children)",
    "term_relationships": "edge of a promoted glossary term (merge_children)",
    "ontology_operation_runs": (
        "committed or accepted-target succeeded runs (merge_resources, merge_operation_runs)"
    ),
    "ontology_operation_events": "events of promoted operation runs (merge_operation_runs)",
    "ontology_operation_input_snapshots": (
        "exact function inputs of promoted operation runs (merge_operation_runs)"
    ),
    "ontology_operation_type_revisions": (
        "policy history of a promoted operation type, relabelled with it "
        "(merge_children, merge_operation_runs)"
    ),
    "ontology_projection_runs": (
        "runs referenced by promoted graph facts or site model children "
        "(merge_layered_main_rows, merge_authored)"
    ),
    "asset_materializations": "promoted assets' and Main-cited events (merge_materializations)",
    "asset_provenance_operations": (
        "operations of promoted lineage units (merge_layered_main_rows, merge_provenance)"
    ),
    "asset_edge_corrections": "corrections of promoted lineage edges (merge_layered_main_rows)",
    "tabular_ontology_materialization_runs": (
        "runs of a promoted mapping (merge_mapping_runs) and the run behind a "
        "promoted time-series publication (merge_layered_timeseries)"
    ),
    "asset_graph_executions": (
        "succeeded extraction runs of promoted documents, so Main does not extract them "
        "again (merge_graph_executions)"
    ),
    "tabular_ontology_property_index_runs": (
        "index runs of a promoted mapping, which certify its runs (merge_mapping_runs)"
    ),
    "entity_resolution_contracts": (
        "copied onto Main as a new contract version (merge_resolution_contracts)"
    ),
    **dict.fromkeys(
        ("entity_graph_revisions", "entity_graph_revision_memberships"),
        "the branch's resolution chain, when it fast-forwards Main's (merge_graph_revisions)",
    ),
    **dict.fromkeys(
        (
            "asset_avatars",
            "asset_custom_field_values",
            "asset_notes",
            "asset_tags",
            "agent_project_assets",
            "document_workspace_attachments",
            "project_asset_pins",
        ),
        "annotation of a Main-visible asset, working copies re-pointed (merge_annotations)",
    ),
    **dict.fromkeys(
        (
            "managed_pipeline_runs",
            "managed_pipeline_run_nodes",
            "managed_pipeline_run_events",
            "managed_pipeline_backfills",
            "ingestion_jobs",
            "transform_usage_events",
        ),
        "run history of a promoted automation, connector or transform (merge_annotations)",
    ),
    **dict.fromkeys(
        (
            "engineering_verification_dispositions",
            "spatial_world_snapshots",
            "spatial_coverage_evidence",
            "ontology_object_state_transitions",
        ),
        "evidence and history of promoted operation runs and objects (merge_annotations)",
    ),
    "ontology_projection_policies": (
        "projection configuration of a Main-visible source, or project-wide (merge_annotations)"
    ),
    "ontology_raw_observations": (
        "extraction items parked for review, of promoted sources (merge_annotations)"
    ),
    "ontology_extraction_reviews": (
        "document extractions held for review, of promoted documents (merge_annotations)"
    ),
    "ontology_graph_fact_proposals": (
        "reviewed graph facts on Main entities, so rejections keep suppressing (merge_annotations)"
    ),
    "agent_engagements": (
        "the branch's build plans, merge gate cleared; an active one is closed when Main "
        "runs one (merge_annotations)"
    ),
    "entity_resolution_decisions": (
        "settled decisions, so Main's next run keeps human review (merge_resolution_history)"
    ),
    **dict.fromkeys(
        ("entity_resolution_runs", "entity_resolution_candidates", "entity_merge_history"),
        "runs, evidence and merge audit of promoted decisions (merge_resolution_history)",
    ),
}

#: Rows no merge promotes; each table's reason says why Main never needs them
#: (``project_branch_history_tables``). They stay with the branch and are
#: removed by its purge.
BRANCH_HISTORY_TABLES: dict[str, str] = BRANCH_HISTORY_REASONS

__all__ = [
    "BRANCH_HISTORY_TABLES",
    "LAYERED_TABLES",
    "MAIN_NAMESPACE_ID",
    "MERGE_IN_PLACE_TABLES",
    "RELABEL_AT_MERGE_TABLES",
    "LayeredTable",
    "MergeInPlaceTable",
]
