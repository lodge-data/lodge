"""Clear redundant relationship read-model output locators.

Revision ID: 0249
Revises: 0248
Create Date: 2026-06-02
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0249"
down_revision: Union[str, None] = "0248"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE entity_relationships
        SET output_locator = NULL
        WHERE output_locator IS NOT NULL
          AND output_locator = jsonb_build_object('relationship_id', id::text)
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE entity_relationships
        SET output_locator = jsonb_build_object('relationship_id', id::text)
        WHERE output_locator IS NULL
        """
    )
