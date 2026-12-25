"""Packed per-entity time-series cache.

A time-series property is a pointer into a source DataTable, resolved by
scanning it. The identity filter cannot prune -- the parquet is ordered by
observation time, so every row group matches every entity -- which made an
entity profile with many such properties take seconds. This table
holds the resolved series so the same read is an index range scan.

One row per source bucket with the observations packed into parallel arrays,
rather than a row per observation: the packed shape costs ~21 bytes per
observation against ~121 for a row apiece, because a row per observation pays
a tuple header and an index entry for every data point.

Revision ID: 0548
Revises: 0547
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0548"
down_revision = "0547"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_timeseries_cache",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("ref_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mapping_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("property_name", sa.String(length=128), nullable=False),
        sa.Column("value_type", sa.String(length=32), nullable=False),
        sa.Column("observed_at", postgresql.ARRAY(sa.DateTime()), nullable=False),
        sa.Column("value_number", postgresql.ARRAY(sa.Float()), nullable=True),
        sa.Column("value_string", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column("value_boolean", postgresql.ARRAY(sa.Boolean()), nullable=True),
        sa.Column("value_datetime", postgresql.ARRAY(sa.DateTime()), nullable=True),
        sa.Column("source_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["ref_id"], ["entity_timeseries_property_refs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["mapping_id"], ["tabular_ontology_mappings.id"], ondelete="CASCADE"
        ),
        # The ref already defines a distinct source bucket; mirroring its key
        # keeps a merged entity's separate stints from collapsing into one.
        sa.UniqueConstraint("ref_id", name="uq_entity_timeseries_cache_ref"),
    )
    # The profile asks for every property of one entity at once: one index
    # range scan per page load instead of a lookup per property.
    op.create_index(
        "ix_entity_timeseries_cache_entity_property",
        "entity_timeseries_cache",
        ["entity_id", "property_name"],
    )
    # Backfill and invalidation both work one mapping at a time. Indexed
    # because it is a delete-cascade FK; an unindexed one turns a mapping
    # delete into a sequential scan of this table.
    op.create_index(
        "ix_entity_timeseries_cache_mapping",
        "entity_timeseries_cache",
        ["mapping_id"],
    )
    op.create_index(
        "ix_entity_timeseries_cache_tenant",
        "entity_timeseries_cache",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_entity_timeseries_cache_tenant", table_name="entity_timeseries_cache")
    op.drop_index("ix_entity_timeseries_cache_mapping", table_name="entity_timeseries_cache")
    op.drop_index(
        "ix_entity_timeseries_cache_entity_property", table_name="entity_timeseries_cache"
    )
    op.drop_table("entity_timeseries_cache")
