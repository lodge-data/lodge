"""Add scale indexes for unstructured ontology projection audits.

Revision ID: 0297
Revises: 0296
Create Date: 2026-06-10

Document-heavy ontology runs audit every eligible source document against its
durable ``entities`` asset execution. Million-page projects need that audit to
use the project-scoped document predicate and the tenant/asset/partition queue
lookup directly instead of falling back to broad single-column scans.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0297"
down_revision = "0296"
branch_labels = None
depends_on = None


_DOCUMENT_INDEX = "ix_documents_ontology_text_project_tenant"
_EXECUTION_INDEX = "ix_asset_graph_exec_ontology_entities_partition"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _DOCUMENT_INDEX,
            "documents",
            ["project_id", "tenant_id", "id"],
            postgresql_concurrently=True,
            postgresql_include=["updated_at"],
            postgresql_where=sa.text(
                "deleted_at IS NULL "
                "AND archived_at IS NULL "
                "AND processing_status = 'complete' "
                "AND kind = 'text' "
                "AND chunk_count > 0"
            ),
            if_not_exists=True,
        )
        op.create_index(
            _EXECUTION_INDEX,
            "asset_graph_executions",
            ["tenant_id", "asset_key", "partition_key"],
            postgresql_concurrently=True,
            postgresql_include=[
                "id",
                "dedupe_key",
                "status",
                "created_at",
                "last_started_at",
                "last_finished_at",
                "dead_lettered_at",
                "updated_at",
            ],
            postgresql_where=sa.text("asset_key = 'entities'"),
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            _EXECUTION_INDEX,
            table_name="asset_graph_executions",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(
            _DOCUMENT_INDEX,
            table_name="documents",
            postgresql_concurrently=True,
            if_exists=True,
        )
