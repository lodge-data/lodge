"""Keep embedding maintenance in step with identity-resolution refreshes.

Revision ID: 0554
Revises: 0553
"""

from alembic import op

revision = "0554"
down_revision = "0553"
branch_labels = None
depends_on = None

_OPTIONS = {
    "autovacuum_vacuum_scale_factor": "0.02",
    "autovacuum_vacuum_threshold": "1000",
    "autovacuum_vacuum_insert_scale_factor": "0.05",
    "autovacuum_vacuum_insert_threshold": "1000",
    "autovacuum_analyze_scale_factor": "0.01",
    "autovacuum_analyze_threshold": "1000",
}


def upgrade() -> None:
    options = ", ".join(f"{key} = {value}" for key, value in _OPTIONS.items())
    op.execute(f"ALTER TABLE entity_embeddings SET ({options})")


def downgrade() -> None:
    options = ", ".join(_OPTIONS)
    op.execute(f"ALTER TABLE entity_embeddings RESET ({options})")
