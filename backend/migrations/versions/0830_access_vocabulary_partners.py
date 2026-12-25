"""Let access administration find the projects that share a dimension with one,
and keep the sharing probes to the caller's own organization.

Reading a project's dimensions, keys and name bindings needs an administration
read receipt for the project that owns each row (the restrictive
``lodge_access_private`` policy). Once projects share a dimension, a row can be
owned by another project of the tenant, so the API must register a receipt for
each of them too. This function names those partner projects. It is a definer
function because the rows that reveal a partner are the ones the caller cannot
read yet, and it answers only for projects of the caller's own organization.

``lodge_access_project_shares_vocabulary`` (added by 0829) is a definer function that took any
project id. It now answers false for a project outside the caller's organization.
``lodge_access_project_governs`` needs no such guard: it runs once per tuple, and its
``lodge_access_in_scope`` test already fails for a project of another organization, so a
second lookup per tuple would only cost time.
"""

from alembic import op

revision = "0830"
down_revision = "0829"
branch_labels = None
depends_on = None

_FUNCTION = "public.lodge_access_vocabulary_partners(uuid)"

_SHARES = """
CREATE OR REPLACE FUNCTION public.lodge_access_project_shares_vocabulary(p_project uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT {visible}(
        EXISTS (SELECT 1 FROM lodge_private.access_shared_tuple_projects s
                WHERE s.project_id = p_project)
        OR EXISTS (SELECT 1 FROM public.access_dimension_names n
                   JOIN public.access_dimensions d ON d.id = n.dimension_id
                   WHERE (n.project_id = p_project AND d.project_id <> p_project)
                      OR (d.project_id = p_project AND n.project_id <> p_project))
        OR (EXISTS (SELECT 1 FROM public.access_tuples t WHERE t.project_id = p_project)
            AND EXISTS (SELECT 1 FROM lodge_private.access_shared_tuple_projects s
                        JOIN public.projects q ON q.id = s.project_id
                        JOIN public.projects me ON me.id = p_project
                        WHERE s.project_id <> p_project
                          AND coalesce(q.tenant_id, q.id) = coalesce(me.tenant_id, me.id)))
    )
$fn$
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.lodge_access_vocabulary_partners(p_project uuid)
        RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp AS $fn$
            SELECT DISTINCT partner.project_id FROM (
                SELECT d.project_id FROM public.access_dimension_names n
                    JOIN public.access_dimensions d ON d.id = n.dimension_id
                    WHERE n.project_id = p_project
                UNION SELECT n.project_id FROM public.access_dimensions d
                    JOIN public.access_dimension_names n ON n.dimension_id = d.id
                    WHERE d.project_id = p_project
                UNION SELECT k.project_id FROM public.access_dimension_names n
                    JOIN public.access_keys k ON k.dimension_id = n.dimension_id
                    WHERE n.project_id = p_project
                UNION SELECT n.project_id FROM public.access_keys k
                    JOIN public.access_dimension_names n ON n.dimension_id = k.dimension_id
                    WHERE k.project_id = p_project
            ) partner
            WHERE partner.project_id <> p_project
              AND public.lodge_access_scope(partner.project_id)
                  = public.lodge_access_scope(p_project)
        $fn$
        """
    )
    guard = "public.lodge_access_scope(p_project) IS NOT NULL"
    op.execute(_SHARES.format(visible=f"{guard} AND "))


def downgrade() -> None:
    op.execute(_SHARES.format(visible=""))
    op.execute(f"DROP FUNCTION IF EXISTS {_FUNCTION}")
