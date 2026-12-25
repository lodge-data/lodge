"""Track cache mutations without revisiting every cached value at publication.

Revision ID: 0629
Revises: 0628
"""

import sqlalchemy as sa
from alembic import op

from backend.models.tables.entity_timeseries_cache_generations import (
    CACHE_GENERATION_TRIGGERS,
    cache_generation_ddl,
)

revision = "0629"
down_revision = "0628"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "entity_timeseries_cache_generations",
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("mapping_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.BigInteger(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["mapping_id"], ["tabular_ontology_mappings.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("entity_id", "mapping_id"),
    )
    op.create_index(
        "ix_entity_ts_cache_generations_mapping",
        "entity_timeseries_cache_generations",
        ["mapping_id"],
    )
    for statement in cache_generation_ddl():
        op.execute(statement)


def downgrade():
    for event in CACHE_GENERATION_TRIGGERS:
        name = f"cache_generation_{event}"
        op.execute(f"DROP TRIGGER trg_{name} ON entity_timeseries_cache")
        op.execute(f"DROP FUNCTION {name}()")
    op.drop_table("entity_timeseries_cache_generations")
