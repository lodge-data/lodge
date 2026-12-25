"""add source_document_id FK on documents for deidentification lineage

Revision ID: 0082
Revises: 0081
Create Date: 2026-04-24 03:35:00.000000

When the HIPAA de-identification endpoint produces a
derivative document, this FK points back to the source — so
lineage is queryable via SQL without having to JSON-scan the
audit_log table. ON DELETE SET NULL: the derivative outlives the
source; the audit trail in audit_log preserves the chain-of-custody.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0082"
down_revision: Union[str, None] = "0081"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("documents", "source_document_id"):
        op.add_column(
            "documents",
            sa.Column(
                "source_document_id",
                sa.Uuid(),
                sa.ForeignKey("documents.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        op.create_index(
            "ix_documents_source_document_id",
            "documents",
            ["source_document_id"],
        )


def downgrade() -> None:
    if _has_column("documents", "source_document_id"):
        op.drop_index("ix_documents_source_document_id", table_name="documents")
        op.drop_column("documents", "source_document_id")
