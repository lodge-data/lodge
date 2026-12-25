"""Check identity coverage against the mapped population, not unrelated tuples."""

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_scope_sql import branch_resource_overlay_predicate_sql

revision = "0857_identity_guard_population"
down_revision = "0856_connector_login_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    scope = branch_resource_overlay_predicate_sql(
        "e", resource_kind="entity", table="entities"
    ).replace(":current_project_branch_id", "p_branch")
    source = (Path(__file__).parents[1] / "sql" / "0857_identity_guard_population.sql").read_text()
    op.execute(source.replace("__ENTITY_SCOPE__", scope))


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_identity_population_complete(uuid,text,uuid[],uuid)")
