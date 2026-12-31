"""Run a connector's signed calls as someone who can still read its project.

``lodge_service_endpoint`` ran every connector webhook and Slack command as the
project's owner. An owner who is not an active member of the project's
organization, such as a Lodge administrator who created the project, reads
nothing there, so each call was refused although the connection worked. When the
owner cannot read the project, the call now runs as the person whose login the
connection uses, if they can. Otherwise the owner is returned as before, which
gives no access. It still grants nothing: whoever is returned keeps only the
access they have.

Revision ID: 0990_connector_endpoint_reader
Revises: 0989_project_delete_indexes
"""

from __future__ import annotations

from alembic import op

revision = "0990_connector_endpoint_reader"
down_revision = "0989_project_delete_indexes"
branch_labels = None
depends_on = None

_FUNCTION = """
    CREATE OR REPLACE FUNCTION public.lodge_service_endpoint(p_kind text, p_id uuid)
    RETURNS TABLE(tenant_id uuid, actor_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $fn$
        SELECT p.tenant_id, {actor}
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

_READER = """COALESCE(
            (
                SELECT candidate.user_id
                FROM (
                    SELECT p.owner_id AS user_id, 1 AS preference
                    UNION ALL
                    SELECT a.owner_user_id, 2
                    FROM public.connector_accounts a
                    WHERE a.id = c.account_id AND a.tenant_id IS NOT DISTINCT FROM p.tenant_id
                ) candidate
                WHERE EXISTS (
                    SELECT 1 FROM lodge_private.readable_project_grants g
                    WHERE g.user_id = candidate.user_id AND g.project_id = p.id
                )
                ORDER BY candidate.preference
                LIMIT 1
            ),
            p.owner_id
        )"""


def upgrade() -> None:
    op.execute(_FUNCTION.format(actor=_READER))


def downgrade() -> None:
    op.execute(_FUNCTION.format(actor="p.owner_id"))
