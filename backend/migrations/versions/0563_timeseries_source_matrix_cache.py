"""Add a source-oriented matrix cache for normalized time series.

Revision ID: 0563
Revises: 0562
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0563"
down_revision = "0562"
branch_labels = None
depends_on = None

_TABLE = "entity_timeseries_source_cache"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "source_ref_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entity_timeseries_source_refs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("timestamp_column", sa.String(128), primary_key=True),
        sa.Column("definition_fingerprint", sa.String(64), nullable=False),
        sa.Column(
            "entity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "mapping_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_mappings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("observed_at", postgresql.ARRAY(sa.DateTime()), nullable=False),
        sa.Column("property_names", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("value_types", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("value_number", postgresql.ARRAY(sa.Float(), dimensions=2), nullable=False),
        sa.Column("value_string", postgresql.ARRAY(sa.Text(), dimensions=2), nullable=False),
        sa.Column("value_boolean", postgresql.ARRAY(sa.Boolean(), dimensions=2), nullable=False),
        sa.Column(
            "value_datetime",
            postgresql.ARRAY(sa.DateTime(), dimensions=2),
            nullable=False,
        ),
    )
    op.create_index("ix_entity_timeseries_source_cache_entity", _TABLE, ["entity_id"])
    op.create_index("ix_entity_timeseries_source_cache_mapping", _TABLE, ["mapping_id"])


def downgrade() -> None:
    op.drop_table(_TABLE)
