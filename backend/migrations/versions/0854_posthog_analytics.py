"""PostHog analytics: the landing visitor id on signups, and first-time milestones.

``self_serve_signups.posthog_distinct_id`` holds the landing page's anonymous
PostHog id, so provisioning can alias the visitor to the user it becomes. The
table is already policed by tenant row security; a new column needs no policy
change.

``analytics_milestones`` records that a tenant (or a user, for the first
sign-in) reached a first-time milestone, so each is reported once. It carries
``tenant_id`` and is policed like every tenant table.

Revision ID: 0854_posthog_analytics
Revises: 0853_computed_value_inputs
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0854_posthog_analytics"
down_revision = "0853_computed_value_inputs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(
        "ALTER TABLE self_serve_signups ADD COLUMN IF NOT EXISTS posthog_distinct_id VARCHAR(64)"
    )
    op.execute(
        """
        CREATE TABLE analytics_milestones (
            subject_id UUID NOT NULL,
            milestone VARCHAR(64) NOT NULL,
            tenant_id UUID NOT NULL,
            reached_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            PRIMARY KEY (subject_id, milestone)
        )
        """
    )
    op.execute("CREATE INDEX ix_analytics_milestones_tenant_id ON analytics_milestones (tenant_id)")
    table = next(
        table for table in tenant_tables(op.get_bind()) if table.name == "analytics_milestones"
    )
    for statement in install_statements(table):
        op.execute(statement)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '1s'")
    op.execute("DROP TABLE analytics_milestones")
    op.execute("ALTER TABLE self_serve_signups DROP COLUMN IF EXISTS posthog_distinct_id")
