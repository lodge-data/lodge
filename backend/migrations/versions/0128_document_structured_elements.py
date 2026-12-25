"""Store structured document elements and chunk metadata.

Revision ID: 0128
Revises: 0127
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0128"
down_revision = "0127"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "document_chunks",
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "document_elements",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("element_index", sa.Integer(), nullable=False),
        sa.Column("element_id", sa.String(length=256), nullable=False),
        sa.Column("element_type", sa.String(length=128), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_as_html", sa.Text(), nullable=True),
        sa.Column("parent_element_id", sa.String(length=256), nullable=True),
        sa.Column(
            "section_path",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_elements_document_id", "document_elements", ["document_id"])
    op.create_index("ix_document_elements_page_number", "document_elements", ["page_number"])
    op.create_index("ix_document_elements_tenant_id", "document_elements", ["tenant_id"])
    op.create_index(
        "ix_document_elements_document_index",
        "document_elements",
        ["document_id", "element_index"],
    )
    op.create_index(
        "ix_document_elements_document_type",
        "document_elements",
        ["document_id", "element_type"],
    )
    op.create_index(
        "ix_document_elements_document_page",
        "document_elements",
        ["document_id", "page_number"],
    )


def downgrade() -> None:
    op.drop_index("ix_document_elements_document_page", table_name="document_elements")
    op.drop_index("ix_document_elements_document_type", table_name="document_elements")
    op.drop_index("ix_document_elements_document_index", table_name="document_elements")
    op.drop_index("ix_document_elements_tenant_id", table_name="document_elements")
    op.drop_index("ix_document_elements_page_number", table_name="document_elements")
    op.drop_index("ix_document_elements_document_id", table_name="document_elements")
    op.drop_table("document_elements")
    op.drop_column("document_chunks", "metadata_json")
