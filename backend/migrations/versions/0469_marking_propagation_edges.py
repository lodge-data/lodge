"""Tie propagated marking assignments to the lineage edge that produced them."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0469"
down_revision: Union[str, None] = "0468"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "access_marking_assignments",
        sa.Column("source_edge_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_access_marking_assignment_source_edge",
        "access_marking_assignments",
        "asset_edges",
        ["source_edge_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_access_marking_assignment_source_edge",
        "access_marking_assignments",
        ["source_edge_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_access_marking_assignment_source_edge",
        table_name="access_marking_assignments",
    )
    op.drop_constraint(
        "fk_access_marking_assignment_source_edge",
        "access_marking_assignments",
        type_="foreignkey",
    )
    op.drop_column("access_marking_assignments", "source_edge_id")
