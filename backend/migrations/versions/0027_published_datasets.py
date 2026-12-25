"""add published_datasets table

Revision ID: 0027
Revises: 0026
Create Date: 2026-04-16 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0027"
down_revision: Union[str, None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "published_datasets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("source_name_at_publish", sa.String(length=1024), nullable=False),
        sa.Column("published_by", sa.Uuid(), nullable=False),
        sa.Column("visibility", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "payload",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "visibility IN ('org', 'personal')",
            name="ck_published_datasets_visibility",
        ),
    )
    op.create_index(
        "ix_published_datasets_project_source_visibility",
        "published_datasets",
        ["project_id", "source_type", "visibility"],
    )
    op.create_index(
        "ix_published_datasets_project_publisher_visibility",
        "published_datasets",
        ["project_id", "published_by", "visibility"],
    )
    op.create_index(
        "ix_published_datasets_source",
        "published_datasets",
        ["source_type", "source_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_published_datasets_source", table_name="published_datasets")
    op.drop_index(
        "ix_published_datasets_project_publisher_visibility",
        table_name="published_datasets",
    )
    op.drop_index(
        "ix_published_datasets_project_source_visibility",
        table_name="published_datasets",
    )
    op.drop_table("published_datasets")
