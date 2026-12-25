"""Add model_card_revisions.documentation_markdown.

Each model version's card now carries its technical documentation: what the model does, how to
run it, its inputs and outputs, its evaluation and failure modes. Uploaded bundles supply it as
MODEL_CARD.md. Existing revisions keep a null value.

Revision ID: 0669
Revises: 0668
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0669"
down_revision = "0668"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Catalog-only (nullable, no default), but a blocked ALTER still queues reads.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column(
        "model_card_revisions", sa.Column("documentation_markdown", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_column("model_card_revisions", "documentation_markdown")
