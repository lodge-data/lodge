"""Add connector_id FK to ingestion_jobs.

Lets the admin sync-history endpoint fetch the last N runs for a
connector without joining through the worker dispatch pathway.
SET NULL on connector delete so a purged connector doesn't lose its
historical job rows — operators may still want to audit the run trail
even after disconnect.

Revision ID: 0143
Revises: 0142
Create Date: 2026-05-01 15:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0143"
down_revision: Union[str, None] = "0142"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "connector_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_ingestion_jobs_connector_id_connector_configs",
        "ingestion_jobs",
        "connector_configs",
        ["connector_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_ingestion_jobs_connector_id",
        "ingestion_jobs",
        ["connector_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_ingestion_jobs_connector_id", table_name="ingestion_jobs")
    op.drop_constraint(
        "fk_ingestion_jobs_connector_id_connector_configs",
        "ingestion_jobs",
        type_="foreignkey",
    )
    op.drop_column("ingestion_jobs", "connector_id")
