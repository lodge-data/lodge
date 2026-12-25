"""add document kind + connector lineage on documents and data_tables

Revision ID: 0013
Revises: 0012
Create Date: 2026-04-06 21:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Document.kind tells us what flavor of artifact this row represents.
    # Defaults to "text" so existing documents stay text-flavored.
    op.add_column(
        "documents",
        sa.Column(
            "kind",
            sa.String(32),
            nullable=False,
            server_default=sa.text("'text'"),
        ),
    )
    op.add_column(
        "documents",
        sa.Column(
            "connector_config_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("connector_configs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_documents_connector_config_id",
        "documents",
        ["connector_config_id"],
    )
    op.create_index("ix_documents_kind", "documents", ["kind"])

    # DataTable lineage so the future tables admin view can group by source.
    op.add_column(
        "data_tables",
        sa.Column(
            "connector_config_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("connector_configs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "data_tables",
        sa.Column("source_path", sa.String(2048), nullable=True),
    )
    op.add_column(
        "data_tables",
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_data_tables_connector_config_id",
        "data_tables",
        ["connector_config_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_data_tables_connector_config_id",
        table_name="data_tables",
    )
    op.drop_column("data_tables", "document_id")
    op.drop_column("data_tables", "source_path")
    op.drop_column("data_tables", "connector_config_id")

    op.drop_index("ix_documents_kind", table_name="documents")
    op.drop_index(
        "ix_documents_connector_config_id",
        table_name="documents",
    )
    op.drop_column("documents", "connector_config_id")
    op.drop_column("documents", "kind")
