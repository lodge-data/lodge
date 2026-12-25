"""Add supports_vision to llm_models.

Vision capability gates the agent's render-and-visually-verify loop:
vision-capable models receive rendered deliverable pages as image
content blocks; non-vision models fall back to structural verification
of the same artifact. Existing rows default to ``false`` and are
refined by the catalog refresh (derived from model input modalities)
or by admin edit.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0311"
down_revision = "0310"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_models",
        sa.Column(
            "supports_vision",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    # Drop the server default once existing rows are backfilled to false;
    # the ORM model carries the application-level default.
    op.alter_column("llm_models", "supports_vision", server_default=None)


def downgrade() -> None:
    op.drop_column("llm_models", "supports_vision")
