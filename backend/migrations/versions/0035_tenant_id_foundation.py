"""add nullable tenant_id column to every persistent table

Revision ID: 0035
Revises: 0034
Create Date: 2026-04-18 10:00:00.000000

Adds a nullable ``tenant_id`` UUID column with an index on every table.
Columns are added inside the transaction (metadata-only ALTER, fast);
indexes are built CONCURRENTLY outside the transaction so production
tables with millions of rows do not block writes during the upgrade.
Rows that predate this migration keep ``tenant_id IS NULL``.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0035"
down_revision: Union[str, None] = "0034"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLES: tuple[str, ...] = (
    "audit_destinations",
    "audit_log",
    "broadcast_messages",
    "connector_configs",
    "connector_stream_states",
    "connector_sync_previews",
    "conversations",
    "data_analysis_notebooks",
    "data_tables",
    "document_chunks",
    "documents",
    "entities",
    "entity_relationships",
    "ingestion_jobs",
    "llm_models",
    "messages",
    "network_mappings",
    "network_workspaces",
    "ontology_schemas",
    "pipeline_audit",
    "pipeline_runs",
    "projects",
    "published_datasets",
    "qualitative_codes",
    "qualitative_document_snapshots",
    "qualitative_notes",
    "qualitative_segment_codes",
    "qualitative_segments",
    "qualitative_workspace_documents",
    "qualitative_workspace_folders",
    "qualitative_workspaces",
    "scheduled_task_state",
    "system_settings",
    "token_usage",
    "users",
    "workspace_snapshots",
)


def _index_name(table: str) -> str:
    return f"ix_{table}_tenant_id"


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
        )

    # CREATE INDEX CONCURRENTLY cannot run inside a transaction. The
    # autocommit_block commits the column-add work above, then issues
    # each CREATE INDEX in its own implicit transaction so neither
    # readers nor writers block on the index build.
    with op.get_context().autocommit_block():
        for table in TABLES:
            op.create_index(
                _index_name(table),
                table,
                ["tenant_id"],
                postgresql_concurrently=True,
                if_not_exists=True,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for table in reversed(TABLES):
            op.drop_index(
                _index_name(table),
                table_name=table,
                postgresql_concurrently=True,
                if_exists=True,
            )

    for table in reversed(TABLES):
        op.drop_column(table, "tenant_id")
