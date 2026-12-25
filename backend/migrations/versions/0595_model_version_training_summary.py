"""Record which algorithm and hyperparameters produced each model version.

A model's ``training_spec.algorithm`` is the strategy a person asked for, such
as ``auto`` or ``linear``; the built-in runner resolves it per task type and
reports the concrete algorithm and parameters in its result manifest. The
version keeps that report so the resolved algorithm stays attached to the
immutable artifact even if a strategy's meaning changes later. Versions
trained before this column, and managed imports, hold an empty object.

Revision ID: 0595
Revises: 0594
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0595"
down_revision = "0594"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "model_versions",
        sa.Column(
            "training_summary",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("model_versions", "training_summary")
