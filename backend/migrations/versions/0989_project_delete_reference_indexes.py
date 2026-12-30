"""Index the references a project delete checks one row at a time.

Deleting a parent row makes Postgres look for rows that still reference it.
With no index on the referencing column it reads the whole child table, once
per deleted parent row. A project with 15 access tuples and 2,644 records spent
most of an hour in the final COMMIT of its deletion this way: every tuple read
``ontology_property_values`` (145 million rows) and some 30 smaller tables, and
every record read ``ontology_operation_runs``.

``access_tuple_id`` was indexed everywhere; ``own_access_tuple_id``, which
references the same table, was not. This indexes every remaining reference to
``access_tuples`` and ``entities``, and those to ``asset_folders``,
``access_rules`` and ``entity_resolution_contracts``, which the same delete
empties.

Each index is partial on ``<column> IS NOT NULL``: ``<column> = $1`` implies the
predicate, so it still serves the check. ``own_access_tuple_id`` is null on
nearly every row, so those indexes stay almost empty and cost writes nothing.
Builds run CONCURRENTLY like 0947, and a retried migration skips finished ones.

``test_project_delete_references_are_indexed`` keeps future ones indexed.

Revision ID: 0989_project_delete_indexes
Revises: 0988_public_app_read_types
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0989_project_delete_indexes"
down_revision = "0988_public_app_read_types"
branch_labels = None
depends_on = None

#: Tables in ``public`` whose ``own_access_tuple_id`` led no index.
OWN_TUPLE_TABLES: tuple[str, ...] = (
    "app_workspaces",
    "asset_folders",
    "connector_configs",
    "conversations",
    "data_tables",
    "document_chunks",
    "document_elements",
    "document_embeddings",
    "document_workspace_embeddings",
    "document_workspaces",
    "documents",
    "entities",
    "entity_brief_snapshots",
    "entity_embeddings",
    "entity_geo_positions",
    "entity_identifier_claims",
    "entity_profile_vectors",
    "entity_profiles",
    "entity_relationships",
    "entity_search_terms",
    "entity_timeseries_cache",
    "entity_timeseries_observations",
    "files",
    "managed_pipeline_definitions",
    "model_assets",
    "network_graph_projection_edges",
    "network_graph_projection_nodes",
    "network_graph_projections",
    "network_mappings",
    "network_workspace_entities",
    "network_workspaces",
    "ontology_operation_runs",
    "ontology_property_provenance",
    "ontology_property_values",
    "ontology_workspaces",
    "published_datasets",
    "spreadsheet_workspaces",
    "tabular_ontology_mappings",
    "transforms",
    "video_workspaces",
    "videos",
    "web_corpora",
)

#: (schema, table, column) for the rest.
OTHER_REFERENCES: tuple[tuple[str, str, str], ...] = (
    ("lodge_private", "access_hold_sources", "rule_id"),
    ("lodge_private", "classification_instance_effects", "rule_id"),
    ("lodge_private", "classification_instance_effects", "tuple_id"),
    ("lodge_private", "history_operation_requirements", "tuple_id"),
    ("lodge_private", "logical_asset_access", "own_access_tuple_id"),
    ("lodge_private", "merged_property_values", "access_tuple_id"),
    ("lodge_private", "operation_rule_contributions", "tuple_id"),
    ("lodge_private", "pipeline_snapshot_evidence", "export_tuple"),
    ("lodge_private", "pipeline_snapshot_evidence", "read_tuple"),
    ("lodge_private", "property_rule_contributions", "tuple_id"),
    ("lodge_private", "sealed_requirements", "tuple_id"),
    ("public", "access_aggregate_releases", "access_tuple_id"),
    ("public", "access_column_requirements", "access_tuple_id"),
    ("public", "access_requirement_contributions", "tuple_id"),
    ("public", "asset_folder_placements", "folder_id"),
    ("public", "asset_folders", "retained_access_tuple_id"),
    ("public", "asset_shortcuts", "folder_id"),
    ("public", "entity_resolution_candidates", "contract_id"),
    ("public", "geofence_occupancies", "geofence_entity_id"),
    ("public", "ontology_operation_runs", "target_entity_id"),
    ("public", "site_model_entity_geometries", "entity_id"),
    ("public", "site_model_versions", "facility_entity_id"),
    ("public", "spatial_frame_transforms", "child_entity_id"),
    ("public", "spatial_frame_transforms", "parent_entity_id"),
)

REFERENCES = (
    *(("public", table, "own_access_tuple_id") for table in OWN_TUPLE_TABLES),
    *OTHER_REFERENCES,
)


def index_name(table: str, column: str) -> str:
    return f"ix_{table}_{column}_fk"


def _has_column(schema: str, table: str, column: str) -> bool:
    """The vector tables are created on first use, some before this column existed."""
    return bool(
        op.get_bind().scalar(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass(:name) "
                "AND attname = :column AND NOT attisdropped)"
            ),
            {"name": f"{schema}.{table}", "column": column},
        )
    )


def upgrade() -> None:
    for schema, table, column in REFERENCES:
        if not _has_column(schema, table, column):
            continue
        ensure_index_concurrently(
            op,
            index_name=index_name(table, column),
            table_name=table,
            schema=schema,
            columns=[column],
            where=sa.text(f"{column} IS NOT NULL"),
            expected_fragments=(
                f"on {schema}.{table} using btree ({column})",
                f"where ({column} is not null)",
            ),
            unexpected_fragments=("unique index",),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
        )


def downgrade() -> None:
    for schema, table, column in REFERENCES:
        drop_index_concurrently(op, index_name(table, column), schema=schema)
