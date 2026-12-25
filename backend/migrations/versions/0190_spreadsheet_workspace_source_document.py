"""add source document binding to spreadsheet workspaces

Revision ID: 0190
Revises: 0189
Create Date: 2026-05-14 09:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0190"
down_revision: Union[str, None] = "0189"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "spreadsheet_workspaces",
        sa.Column("source_document_id", sa.Uuid(), nullable=True),
    )
    op.create_index(
        "ix_spreadsheet_workspaces_source_document_id",
        "spreadsheet_workspaces",
        ["source_document_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_spreadsheet_workspaces_source_document_id_documents",
        "spreadsheet_workspaces",
        "documents",
        ["source_document_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_spreadsheet_workspaces_source_document_id_documents",
        "spreadsheet_workspaces",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_spreadsheet_workspaces_source_document_id",
        table_name="spreadsheet_workspaces",
    )
    op.drop_column("spreadsheet_workspaces", "source_document_id")
