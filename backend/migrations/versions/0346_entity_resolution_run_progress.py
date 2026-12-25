"""Live stage progress on entity resolution runs.

Resolution runs now execute asynchronously in the worker; the runner writes
stage progress ({"stage", "stage_index", "stage_total", "detail", "updated_at"})
into this column in short, separately committed transactions so the admin UI
can render live progress while the run's main transaction is still open.

Revision ID: 0346
Revises: 0345
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0346"
down_revision = "0345"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_runs",
        sa.Column(
            "progress",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("entity_resolution_runs", "progress")
