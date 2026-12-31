"""Keep ``/lodge`` working while a Slack connection's sync is only being retried.

``lodge_slack_connections`` returned active connections alone, so a sync that
failed for a reason a retry clears, such as Lodge not being in any chosen channel
yet, also took a workspace's forms away. It now returns every connection in
service, as ``connection_in_service`` defines it for the rest of the app. A
revoked sign-in still returns nothing.

Revision ID: 0991_slack_in_service
Revises: 0990_connector_endpoint_reader
"""

from __future__ import annotations

from alembic import op

revision = "0991_slack_in_service"
down_revision = "0990_connector_endpoint_reader"
branch_labels = None
depends_on = None

_ACTIVE = "c.status = 'active'"
_IN_SERVICE = """(c.status = 'active' OR (c.status = 'error' AND c.last_error_kind IN
                ('rate_limited', 'upstream_5xx', 'network', 'unknown')))"""


def _replace(condition: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.lodge_slack_connections(p_workspace text)
        RETURNS TABLE(connector_id uuid, tenant_id uuid, project_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
        AS $fn$
            SELECT c.id, c.tenant_id, c.project_id
            FROM public.connector_configs c
            WHERE c.connector_type = 'slack' AND {condition}
              AND c.project_branch_id IS NULL
              AND c.config_json ->> 'workspace_id' = p_workspace
            ORDER BY c.created_at, c.id
        $fn$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.lodge_slack_connections(text) FROM PUBLIC")


def upgrade() -> None:
    _replace(_IN_SERVICE)


def downgrade() -> None:
    _replace(_ACTIVE)
