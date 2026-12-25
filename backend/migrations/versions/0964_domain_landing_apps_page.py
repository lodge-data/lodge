"""A custom domain path can open the organization's Apps page.

A landing used to name one app. It now says what it opens: ``app`` (the app
it names, as before) or ``apps_page`` (the organization's Apps page, which
lists each visitor's own apps and names no app).

Revision ID: 0964_domain_landing_apps_page
Revises: 0963_guest_app_grants
"""

from alembic import op

revision = "0964_domain_landing_apps_page"
down_revision = "0963_guest_app_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE tenant_domain_landings
            ADD COLUMN opens text NOT NULL DEFAULT 'app'
                CONSTRAINT ck_tenant_domain_landings_opens CHECK (opens IN ('app', 'apps_page')),
            ALTER COLUMN app_workspace_id DROP NOT NULL,
            ADD CONSTRAINT ck_tenant_domain_landings_target
                CHECK ((opens = 'app') = (app_workspace_id IS NOT NULL))
    """)


def downgrade() -> None:
    op.execute("DELETE FROM tenant_domain_landings WHERE opens = 'apps_page'")
    op.execute("""
        ALTER TABLE tenant_domain_landings
            DROP CONSTRAINT ck_tenant_domain_landings_target,
            DROP COLUMN opens,
            ALTER COLUMN app_workspace_id SET NOT NULL
    """)
