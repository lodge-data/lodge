"""Permit shared related pages only while every bundled edge is open."""

from alembic import op

revision = "0835"
down_revision = "0834_standard_model_artifacts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION public.lodge_open_related_entity_page_fence(p_project uuid) RETURNS text
        LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp AS $fn$
        DECLARE
            fence text;
            caller_role text := CASE current_setting('role')
                WHEN 'none' THEN session_user ELSE current_setting('role') END;
            privileged boolean;
        BEGIN
            SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE')
              INTO privileged
              FROM pg_roles r JOIN pg_class c ON c.oid = 'public.access_tuples'::regclass
             WHERE r.rolname = caller_role;
            -- Match the project-read boundary before revealing whether bundles
            -- are open. Tenant and principal checks still run in the base fence.
            IF NOT coalesce(privileged, false) AND (
                EXISTS (SELECT 1 FROM public.principal_readable_projects r
                    WHERE r.project_id = p_project
                      AND r.principal_kind = current_setting('lodge.principal_kind', true)
                      AND r.principal_id = current_setting('lodge.principal_id', true)
                      AND (NULLIF(current_setting('lodge.tenant_id', true), '') IS NULL
                           OR r.tenant_id IS NULL
                           OR r.tenant_id =
                              NULLIF(current_setting('lodge.tenant_id', true), '')::uuid))
                OR EXISTS (SELECT 1 FROM public.lodge_tenant_read_projects() AS p(project_id)
                    WHERE p.project_id = p_project)
                OR EXISTS (SELECT 1 FROM public.lodge_viewer_source_projects() AS p(project_id)
                    WHERE p.project_id = p_project)
                OR p_project = NULLIF(current_setting('lodge.viewer_project_id', true), '')::uuid
            ) IS NOT TRUE THEN RETURN NULL; END IF;
            fence := public.lodge_open_entity_page_fence(p_project);
            IF fence IS NULL THEN RETURN NULL; END IF;
            -- Hold the relation lock while checking its live policies and rows.
            -- A new or changed read policy can make a formerly open bundle
            -- caller-dependent; do not share until that policy is reviewed.
            PERFORM 1 FROM public.tabular_relationship_bundles LIMIT 0;
            IF NOT EXISTS (
                SELECT 1 FROM pg_class c
                WHERE c.oid = 'public.tabular_relationship_bundles'::regclass
                  AND c.relrowsecurity AND NOT c.relforcerowsecurity
                  AND pg_has_role(current_user, c.relowner, 'USAGE')
            ) OR (
                SELECT encode(public.digest(convert_to(
                    string_agg(concat_ws('|', policyname, permissive, roles::text,
                                         cmd, coalesce(qual, '')),
                               E'\\n' ORDER BY policyname), 'UTF8'), 'sha256'), 'hex')
                FROM pg_policies WHERE schemaname = 'public'
                  AND tablename = 'tabular_relationship_bundles'
                  AND cmd IN ('SELECT', 'ALL')
            ) IS DISTINCT FROM '3d0e7a959485503eea3e9003ae42f66cbc25c8e5880e541524151d0585c95939'
            THEN RETURN NULL; END IF;
            -- A bundle carries the source's requirement and one requirement per
            -- relationship slot. An unresolved bundle can also be hidden by RLS.
            IF EXISTS (
                SELECT 1 FROM public.tabular_relationship_bundles b
                WHERE b.project_id = p_project AND (
                    NOT b.access_resolved OR b.access_tuple_id IS NOT NULL
                    OR b.access_tuple_ids IS NOT NULL
                )
            ) THEN RETURN NULL; END IF;
            RETURN fence;
        END
        $fn$;
        REVOKE ALL ON FUNCTION public.lodge_open_related_entity_page_fence(uuid) FROM PUBLIC;
        DO $grant$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
                GRANT EXECUTE ON FUNCTION public.lodge_open_related_entity_page_fence(uuid)
                    TO lodge_app;
            END IF;
        END $grant$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_open_related_entity_page_fence(uuid)")
