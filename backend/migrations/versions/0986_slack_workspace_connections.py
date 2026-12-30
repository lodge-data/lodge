"""Find the connections a Slack workspace's ``/lodge`` command can reach.

The command names only the workspace it was typed in, not a connection, and row
security shows a request without a signed-in person none. The function returns the
ids of the Main connections signed in to that workspace. It grants nothing: the
request still has to carry Slack's signature for that connection's app, and each
person is then matched and acts with their own access.

Revision ID: 0986_slack_connections
Revises: 0985_readable_projects_orgs
"""

from __future__ import annotations

from alembic import op

revision = "0986_slack_connections"
down_revision = "0985_readable_projects_orgs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.lodge_slack_connections(p_workspace text)
        RETURNS TABLE(connector_id uuid, tenant_id uuid, project_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
        AS $fn$
            SELECT c.id, c.tenant_id, c.project_id
            FROM public.connector_configs c
            WHERE c.connector_type = 'slack' AND c.status = 'active'
              AND c.project_branch_id IS NULL
              AND c.config_json ->> 'workspace_id' = p_workspace
            ORDER BY c.created_at, c.id
        $fn$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.lodge_slack_connections(text) FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.lodge_slack_connections(text)")
