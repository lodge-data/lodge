"""Track source resolution run on entity resolution decisions.

Revision ID: 0251
Revises: 0250
Create Date: 2026-06-02
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0251"
down_revision: Union[str, None] = "0250"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_decisions",
        sa.Column("resolution_run_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "entity_resolution_decisions_resolution_run_id_fkey",
        "entity_resolution_decisions",
        "entity_resolution_runs",
        ["resolution_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_entity_resolution_decision_resolution_run",
        "entity_resolution_decisions",
        ["resolution_run_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_resolution_decision_resolution_run",
        table_name="entity_resolution_decisions",
    )
    op.drop_constraint(
        "entity_resolution_decisions_resolution_run_id_fkey",
        "entity_resolution_decisions",
        type_="foreignkey",
    )
    op.drop_column("entity_resolution_decisions", "resolution_run_id")
