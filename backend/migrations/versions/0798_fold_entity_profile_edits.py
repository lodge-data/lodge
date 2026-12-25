"""Fold merged members' profile edits onto their survivor in SQL."""

from pathlib import Path

from alembic import op

revision = "0798"
down_revision = "0797"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0798_fold_entity_profile_edits.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS public.lodge_fold_entity_profile_edits(uuid,uuid,uuid[]);
        DROP FUNCTION IF EXISTS lodge_private.foldable_profile_properties(uuid,uuid,uuid,jsonb);
        DROP FUNCTION IF EXISTS lodge_private.field_requirement(uuid,uuid,text);
        """
    )
