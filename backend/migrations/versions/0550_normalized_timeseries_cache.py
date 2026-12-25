"""Allow packed caches to belong to normalized source refs.

Revision ID: 0550
Revises: 0549
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0550"
down_revision = "0549"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("entity_timeseries_cache", "ref_id", nullable=True)
    op.add_column(
        "entity_timeseries_cache",
        sa.Column("source_ref_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "entity_timeseries_cache", sa.Column("definition_fingerprint", sa.String(64), nullable=True)
    )
    op.create_foreign_key(
        "fk_entity_timeseries_cache_source",
        "entity_timeseries_cache",
        "entity_timeseries_source_refs",
        ["source_ref_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_entity_timeseries_cache_source",
        "entity_timeseries_cache",
        ["source_ref_id", "property_name"],
        unique=True,
    )
    op.create_check_constraint(
        "ck_entity_timeseries_cache_source",
        "entity_timeseries_cache",
        "(ref_id IS NOT NULL AND source_ref_id IS NULL) OR "
        "(ref_id IS NULL AND source_ref_id IS NOT NULL AND definition_fingerprint IS NOT NULL)",
    )


def downgrade():
    # Only derived normalized caches are removed; the source refs and their evidence remain.
    op.execute("DELETE FROM entity_timeseries_cache WHERE source_ref_id IS NOT NULL")
    op.drop_constraint(
        "ck_entity_timeseries_cache_source", "entity_timeseries_cache", type_="check"
    )
    op.drop_index("ix_entity_timeseries_cache_source", table_name="entity_timeseries_cache")
    op.drop_constraint(
        "fk_entity_timeseries_cache_source", "entity_timeseries_cache", type_="foreignkey"
    )
    op.drop_column("entity_timeseries_cache", "definition_fingerprint")
    op.drop_column("entity_timeseries_cache", "source_ref_id")
    op.alter_column("entity_timeseries_cache", "ref_id", nullable=False)
