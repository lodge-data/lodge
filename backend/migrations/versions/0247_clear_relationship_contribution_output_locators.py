"""Clear redundant relationship contribution output locators.

Revision ID: 0247
Revises: 0246
Create Date: 2026-06-02
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0247"
down_revision: Union[str, None] = "0246"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE ontology_relationship_contributions
        SET output_locator = NULL
        WHERE output_locator IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE ontology_relationship_contributions
        SET output_locator = jsonb_build_object('relationship_id', relationship_id::text)
        WHERE output_locator IS NULL
          AND relationship_id IS NOT NULL
        """
    )
