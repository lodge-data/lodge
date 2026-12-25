"""Teach the planner that entity project and tenant scopes are correlated."""

from alembic import op

revision = "0875_entity_scope_statistics"
down_revision = "0874_file_storage_pins"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '60s'")
    op.execute(
        "CREATE STATISTICS IF NOT EXISTS public.st_entities_project_tenant "
        "(dependencies, mcv) ON project_id, tenant_id FROM public.entities"
    )
    op.execute("ANALYZE public.entities (project_id, tenant_id)")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP STATISTICS IF EXISTS public.st_entities_project_tenant")
