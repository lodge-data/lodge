"""Find the person a token- or signature-authenticated endpoint acts for.

Machine telemetry gateways, connector webhooks and external pipeline triggers
call in with a token or a signature, not a signed-in person. Row security shows
such a request no connector or trigger, so every valid call was refused as
unknown. ``lodge_service_endpoint`` returns only the ids needed to run the
request as the person accountable for it: the project owner for a connector,
the pipeline owner (or project owner) for a trigger. It grants nothing; the
request still has to verify the token or signature, and reads under that
person's access.

Revision ID: 0976_service_endpoint_owner
Revises: 0975_library_transfer_owner_read
"""

from __future__ import annotations

from alembic import op

revision = "0976_service_endpoint_owner"
down_revision = "0975_library_transfer_owner_read"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.lodge_service_endpoint(p_kind text, p_id uuid)
        RETURNS TABLE(tenant_id uuid, actor_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
        AS $fn$
            SELECT p.tenant_id, p.owner_id
            FROM public.connector_configs c JOIN public.projects p ON p.id = c.project_id
            WHERE p_kind = 'connector' AND c.id = p_id
            UNION ALL
            SELECT p.tenant_id, COALESCE(d.owner_id, p.owner_id)
            FROM public.managed_pipeline_triggers t
            JOIN public.managed_pipeline_definitions d ON d.id = t.definition_id
            JOIN public.projects p ON p.id = t.project_id
            WHERE p_kind = 'trigger' AND t.id = p_id AND t.trigger_type = 'webhook'
        $fn$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.lodge_service_endpoint(text, uuid) FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.lodge_service_endpoint(text, uuid)")
