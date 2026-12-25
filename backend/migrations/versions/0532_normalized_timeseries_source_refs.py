"""Store time-series source buckets separately from property definitions."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0532"
down_revision: Union[str, None] = "0531"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _scope_columns() -> list[sa.Column]:
    return [
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_branch_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "entity_timeseries_property_definitions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        *_scope_columns(),
        sa.Column(
            "mapping_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("definition_fingerprint", sa.String(64), nullable=False),
        sa.Column("property_name", sa.String(128), nullable=False),
        sa.Column("timestamp_column", sa.String(128), nullable=False),
        sa.Column("value_column", sa.String(128), nullable=False),
        sa.Column("value_type", sa.String(32), nullable=False),
        sa.Column("shadow", sa.String(32), nullable=False, server_default="latest"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "uq_entity_ts_property_definition",
        "entity_timeseries_property_definitions",
        ["mapping_id", "project_branch_id", "definition_fingerprint", "property_name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_entity_ts_property_definitions_mapping",
        "entity_timeseries_property_definitions",
        ["mapping_id"],
    )

    op.create_table(
        "entity_timeseries_source_refs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        *_scope_columns(),
        sa.Column(
            "entity_id",
            UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "mapping_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "datatable_id",
            UUID(as_uuid=True),
            sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("definition_fingerprint", sa.String(64), nullable=False),
        sa.Column("identity_filter_key", sa.String(512), nullable=False),
        sa.Column("identity_filter", JSONB, nullable=False, server_default="{}"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "uq_entity_ts_source_ref",
        "entity_timeseries_source_refs",
        ["entity_id", "mapping_id", "project_branch_id", "identity_filter_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    for name, column in (
        ("ix_entity_ts_source_refs_mapping", "mapping_id"),
        ("ix_entity_ts_source_refs_datatable", "datatable_id"),
        ("ix_entity_ts_source_refs_entity", "entity_id"),
    ):
        op.create_index(name, "entity_timeseries_source_refs", [column])

    op.create_table(
        "entity_timeseries_source_ref_coverage",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        *_scope_columns(),
        sa.Column(
            "mapping_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "materialization_run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_materialization_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("definition_fingerprint", sa.String(64), nullable=False),
        sa.Column("source_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("definition_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "uq_entity_ts_source_ref_coverage",
        "entity_timeseries_source_ref_coverage",
        ["mapping_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_entity_ts_source_ref_coverage_mapping",
        "entity_timeseries_source_ref_coverage",
        ["mapping_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_ts_source_ref_coverage_mapping",
        table_name="entity_timeseries_source_ref_coverage",
    )
    op.drop_index(
        "uq_entity_ts_source_ref_coverage",
        table_name="entity_timeseries_source_ref_coverage",
    )
    op.drop_table("entity_timeseries_source_ref_coverage")
    for name in (
        "ix_entity_ts_source_refs_entity",
        "ix_entity_ts_source_refs_datatable",
        "ix_entity_ts_source_refs_mapping",
        "uq_entity_ts_source_ref",
    ):
        op.drop_index(name, table_name="entity_timeseries_source_refs")
    op.drop_table("entity_timeseries_source_refs")
    op.drop_index(
        "ix_entity_ts_property_definitions_mapping",
        table_name="entity_timeseries_property_definitions",
    )
    op.drop_index(
        "uq_entity_ts_property_definition",
        table_name="entity_timeseries_property_definitions",
    )
    op.drop_table("entity_timeseries_property_definitions")
