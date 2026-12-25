"""Make managed-pipeline writeback artifact columns nullable.

A notification/alert writeback node is self-contained: its config carries the
severity, subject, message template, and delivery destination, so it can run
standalone (as a root node) and send its configured message with no attached
deliverable. The upstream artifact is now optional; ``artifact_kind`` and
``artifact_id`` become nullable so a standalone effect persists with no
artifact. Effects wired to an upstream producer still stamp both columns.

Revision ID: 0351
Revises: 0350
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0351"
down_revision = "0350"
branch_labels = None
depends_on = None

_TABLE = "managed_pipeline_writeback_effects"


def upgrade() -> None:
    op.alter_column(
        _TABLE,
        "artifact_kind",
        existing_type=sa.String(length=64),
        nullable=True,
    )
    op.alter_column(
        _TABLE,
        "artifact_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        _TABLE,
        "artifact_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    op.alter_column(
        _TABLE,
        "artifact_kind",
        existing_type=sa.String(length=64),
        nullable=False,
    )
