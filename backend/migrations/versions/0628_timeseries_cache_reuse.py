"""Pin verified timeline cache reuse to an exact source and cache revision.

Revision ID: 0628
Revises: 0627
"""

import sqlalchemy as sa
from alembic import op

revision = "0628"
down_revision = "0627"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_timeseries_cache_reuse",
        sa.Column("source_ref_id", sa.Uuid(), nullable=False),
        sa.Column("cache_fingerprint", sa.String(64), nullable=False),
        sa.Column("cache_updated_at", sa.DateTime(), nullable=False),
        sa.Column("definition_fingerprint", sa.String(64), nullable=False),
        sa.Column("source_transaction_id", sa.Uuid(), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("identity_filter_key", sa.String(512), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("materialization_run_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_ref_id"], ["entity_timeseries_source_refs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["materialization_run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("source_ref_id", "cache_fingerprint", "cache_updated_at"),
    )
    op.create_index(
        "ix_entity_timeseries_cache_reuse_materialization_run_id",
        "entity_timeseries_cache_reuse",
        ["materialization_run_id"],
    )


def downgrade() -> None:
    op.drop_table("entity_timeseries_cache_reuse")
