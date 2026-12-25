"""Adoption triggers probe each member branch by the full unique key.

The version 2 triggers matched the member label with ``= ANY(ARRAY(...))``.
Where the label is not the first column of the unique key (every
``tenant_id, project_id, project_branch_id, ...`` key), Postgres applied it as
a filter, so each inserted Main row walked the index range of the key's
leading columns. On ``ontology_relationship_contributions`` that range is
every contribution in the project, so a large relationship load ran past the
statement timeout. Version 3
(``families_v3`` in ``backend/migrations/adoption_triggers.py``) loops over the
member branches and looks each one up with every key column as an equality.
Which members each table adopts is unchanged.

``ADOPTION_KEYS`` and ``MEMBERSHIP_TABLES`` are the snapshot of the layered
tables' labelled unique keys at this revision.

Revision ID: 0861_adoption_unique_probes
Revises: 0860_graph_execution_debounce
"""

from alembic import op

from backend.migrations.adoption_triggers import AdoptionKey, families_v2, families_v3
from backend.migrations.generated_triggers import install_statements
from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps

revision = "0861_adoption_unique_probes"
down_revision = "0860_graph_execution_debounce"
branch_labels = None
depends_on = None

MEMBERSHIP_TABLES = (
    "entity_tabular_contributions",
    "entity_timeseries_property_refs",
    "ontology_property_values",
    "tabular_relationship_assertions",
    "tabular_relationship_bundles",
)

ADOPTION_KEYS = (
    AdoptionKey(
        "asset_edges",
        "uq_asset_edge_endpoints_type",
        "project_branch_id",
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
        nullable=("tenant_id", "locator", "downstream_locator"),
    ),
    AdoptionKey(
        "asset_unit_provenance",
        "ux_asset_unit_provenance_current_key",
        "project_branch_id",
        ("tenant_id", "asset_kind", "asset_id", "unit_key"),
        nullable=("tenant_id",),
    ),
    AdoptionKey(
        "entity_document_contributions",
        "uq_entity_doc_contrib_entity",
        "project_branch_id",
        ("tenant_id", "document_id", "entity_id"),
        present=("entity_id",),
        nullable=("tenant_id",),
    ),
    AdoptionKey(
        "entity_document_contributions",
        "uq_entity_doc_contrib_relationship",
        "project_branch_id",
        ("tenant_id", "document_id", "relationship_id"),
        present=("relationship_id",),
        nullable=("tenant_id",),
    ),
    AdoptionKey(
        "entity_embeddings",
        "uq_entity_embeddings_entity_model",
        "project_branch_id",
        ("entity_id", "model_version"),
    ),
    AdoptionKey(
        "entity_geo_positions",
        "uq_entity_geo_positions_entity_branch",
        "project_branch_id",
        ("entity_id",),
    ),
    AdoptionKey(
        "entity_profiles",
        "uq_entity_profiles_entity",
        "project_branch_id",
        ("tenant_id", "project_id", "entity_id"),
        nullable=("tenant_id",),
    ),
    AdoptionKey(
        "entity_timeseries_observations",
        "uq_entity_ts_observations_dedup",
        "project_branch_id",
        ("entity_id", "property_name", "deduplication_key"),
    ),
    AdoptionKey(
        "entity_timeseries_property_definitions",
        "uq_entity_ts_property_definition",
        "project_branch_id",
        ("mapping_id", "definition_fingerprint", "property_name"),
    ),
    AdoptionKey(
        "entity_timeseries_property_refs",
        "ix_entity_ts_refs_entity_property_source",
        "project_branch_id",
        ("entity_id", "property_name", "mapping_id", "identity_filter_key"),
    ),
    AdoptionKey(
        "entity_timeseries_source_ref_coverage",
        "uq_entity_ts_source_ref_coverage",
        "project_branch_id",
        ("mapping_id",),
    ),
    AdoptionKey(
        "entity_timeseries_source_refs",
        "uq_entity_ts_source_ref",
        "project_branch_id",
        ("entity_id", "mapping_id", "identity_filter_key"),
    ),
    AdoptionKey(
        "ontology_entity_contributions",
        "uq_ontology_entity_contribution_scope",
        "project_branch_id",
        (
            "tenant_id",
            "project_id",
            "source_asset_kind",
            "source_asset_id",
            "write_scope",
            "contribution_key",
        ),
        nullable=("tenant_id", "write_scope"),
    ),
    AdoptionKey(
        "ontology_object_states",
        "uq_ontology_object_state_entity",
        "project_branch_id",
        ("tenant_id", "entity_id"),
        nullable=("tenant_id",),
    ),
    AdoptionKey(
        "ontology_property_values",
        "ix_ontology_prop_values_entity_property",
        "project_branch_id",
        ("entity_id", "property_name"),
        present=("entity_id",),
    ),
    AdoptionKey(
        "ontology_property_values",
        "ix_ontology_prop_values_relationship_property",
        "project_branch_id",
        ("relationship_id", "property_name"),
        present=("relationship_id",),
    ),
    AdoptionKey(
        "ontology_relationship_contributions",
        "uq_ontology_relationship_contribution_scope",
        "project_branch_id",
        (
            "tenant_id",
            "project_id",
            "source_asset_kind",
            "source_asset_id",
            "write_scope",
            "contribution_key",
        ),
        nullable=("tenant_id", "write_scope"),
    ),
    AdoptionKey(
        "tabular_relationship_assertions",
        "tabular_relationship_assertions_pkey",
        "branch_scope_id",
        ("assertion_id",),
    ),
    AdoptionKey(
        "tabular_relationship_bundles",
        "tabular_relationship_bundles_pkey",
        "branch_scope_id",
        ("bundle_id",),
    ),
    AdoptionKey(
        "tabular_relationship_bundles",
        "uq_tabular_relationship_bundle_source_row",
        "branch_scope_id",
        ("mapping_id", "row_key", "chunk_ordinal"),
    ),
)


def upgrade() -> None:
    execute_with_lock_retries(
        op, trigger_steps(install_statements(families_v3(ADOPTION_KEYS, MEMBERSHIP_TABLES)))
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op, trigger_steps(install_statements(families_v2(ADOPTION_KEYS, MEMBERSHIP_TABLES)))
    )
