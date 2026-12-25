"""Let detached property indexing consume the parent run ledger.

Revision ID: 0519
Revises: 0518
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0519"
down_revision: Union[str, None] = "0518"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tabular_ontology_property_index_runs",
        sa.Column("scratch_generation", sa.Uuid(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("tabular_ontology_property_index_runs", "scratch_generation")
