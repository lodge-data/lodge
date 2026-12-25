"""Patch admitted current profile overrides without disclosing the full cache."""

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import main_owned_sql

revision = "0734"
down_revision = "0723"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = (Path(__file__).parents[1] / "sql" / "0734_current_profile_edits.sql").read_text()
    op.execute(source.replace("%MAIN_PROFILE%", main_owned_sql("p", table="entity_profiles")))


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_patch_current_profile(text,text,text)")
    op.execute("DROP FUNCTION public.lodge_current_profile_edit_context(uuid,uuid,uuid)")
    op.execute("DROP FUNCTION lodge_private.current_profile_authority_digest(uuid,uuid)")
