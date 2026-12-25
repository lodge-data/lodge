"""List a project's access dimensions from its own bindings.

Reading a project's dimensions filtered ``access_dimensions`` with
``lodge_access_dimension_in_project(id, project)``. That function is a security
definer, so Postgres calls it once for every dimension in the database, and the
access worker reads once per batch of records it re-checks. This function returns
the same set from the project's name bindings instead.

Revision ID: 0886_project_dimension_ids
Revises: 0885_writer_skips_own_scan
"""

from alembic import op

revision = "0886_project_dimension_ids"
down_revision = "0885_writer_skips_own_scan"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The same visibility as lodge_access_dimension_in_project: a dimension the
    # project names, in a tenant the caller may see.
    op.execute("""
        CREATE FUNCTION public.lodge_access_project_dimension_ids(p_project uuid)
        RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER ROWS 30
        SET search_path = pg_catalog, public, pg_temp AS $fn$
            SELECT n.dimension_id FROM public.access_dimension_names n
            JOIN public.projects p ON p.id = n.project_id
            WHERE n.project_id = p_project
              AND public.lodge_access_tenant_visible(p.tenant_id)
        $fn$;
        REVOKE ALL ON FUNCTION public.lodge_access_project_dimension_ids(uuid) FROM PUBLIC;
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION public.lodge_access_project_dimension_ids(uuid)
                    TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.lodge_access_project_dimension_ids(uuid)")
