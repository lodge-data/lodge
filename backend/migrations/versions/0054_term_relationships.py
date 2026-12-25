"""create term_relationships table

Revision ID: 0054
Revises: 0053
Create Date: 2026-04-18 21:20:00.000000

Directed relationships between glossary terms. See
``backend/models/term_relationship.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0054"
down_revision: Union[str, None] = "0053"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("term_relationships"):
        return
    op.create_table(
        "term_relationships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "term_id",
            sa.Uuid(),
            sa.ForeignKey("glossary_terms.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "related_term_id",
            sa.Uuid(),
            sa.ForeignKey("glossary_terms.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("relationship_type", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "term_id <> related_term_id",
            name="ck_term_relationship_no_self",
        ),
    )
    op.create_index(
        "uq_term_relationship",
        "term_relationships",
        ["tenant_id", "term_id", "related_term_id", "relationship_type"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_term_relationship_forward",
        "term_relationships",
        ["tenant_id", "term_id"],
    )
    op.create_index(
        "ix_term_relationship_reverse",
        "term_relationships",
        ["tenant_id", "related_term_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_term_relationship_reverse", table_name="term_relationships")
    op.drop_index("ix_term_relationship_forward", table_name="term_relationships")
    op.drop_index("uq_term_relationship", table_name="term_relationships")
    op.drop_table("term_relationships")
