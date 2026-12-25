"""Add last_sync_summary to connector_configs.

Carries IngestionJob.result_details (reconciliation counts +
source-finalize details) onto the connector row so the admin UI can
surface conflicts without joining back through ingestion_jobs —
IngestionJob has no FK to ConnectorConfig.

Revision ID: 0141
Revises: 0140
Create Date: 2026-05-01 14:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0141"
down_revision: Union[str, None] = "0140"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "connector_configs",
        sa.Column(
            "last_sync_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("connector_configs", "last_sync_summary")
