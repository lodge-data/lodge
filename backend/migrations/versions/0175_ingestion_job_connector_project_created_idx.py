"""Add composite index on ingestion_jobs(connector_id, project_id, created_at DESC).

The managed-pipelines connector observe path runs::

    SELECT ... FROM ingestion_jobs
     WHERE connector_id = $1 AND project_id = $2
     ORDER BY created_at DESC
     LIMIT 1

once per connector_sync node every time a pipeline run advances. The
existing single-column index ``ix_ingestion_jobs_connector_id`` (added
in 0143) narrows to the connector's rows but leaves Postgres to sort
``created_at`` in memory, which becomes a real cost for connectors
with thousands of historical jobs. This composite index turns the
lookup into an index-only scan with the sort served from the index.

Revision ID: 0175
Revises: 0174
Create Date: 2026-05-08 04:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0175"
down_revision: Union[str, None] = "0174"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_INDEX_NAME = "ix_ingestion_jobs_connector_project_created"


def upgrade() -> None:
    op.create_index(
        _INDEX_NAME,
        "ingestion_jobs",
        ["connector_id", "project_id", "created_at"],
        postgresql_using="btree",
        postgresql_ops={"created_at": "DESC"},
    )


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="ingestion_jobs")
