"""Find records by name from the name index when row security applies.

``ix_entities_active_type_normalized_name`` indexes an expression over the
name. Postgres will not evaluate that expression ahead of a row policy, so for
the runtime role the index stopped at ``entity_type`` and every record of the
type was read to compare its name. This function reads the index as the table's
owner and returns record ids only. The caller selects from ``entities`` by those
ids, so its own row policies still decide which of them it may see.

Revision ID: 0978_entity_name_candidates
Revises: 0977_function_execute_grants
"""

from __future__ import annotations

from alembic import op

revision = "0978_entity_name_candidates"
down_revision = "0977_function_execute_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Two statements because "tenant_id = NULL" and IS NOT DISTINCT FROM cannot
    # both use the index. A NULL type means every type the project defines.
    op.execute(r"""
        CREATE FUNCTION public.lodge_entity_ids_by_name(
            p_project uuid, p_tenant uuid, p_type text, p_names text[])
        RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER ROWS 10
        SET search_path = pg_catalog, public, pg_temp AS $fn$
        DECLARE types text[];
        BEGIN
            IF NOT public.lodge_access_tenant_visible(p_tenant) THEN RETURN; END IF;
            types := CASE WHEN p_type IS NOT NULL THEN ARRAY[p_type] ELSE ARRAY(
                SELECT DISTINCT d.name FROM public.entity_type_definitions d
                WHERE d.project_id = p_project) END;
            IF p_tenant IS NULL THEN
                RETURN QUERY SELECT e.id FROM public.entities e
                WHERE e.project_id = p_project AND e.tenant_id IS NULL
                  AND e.entity_type = ANY(types) AND e.archived_at IS NULL
                  AND nullif(lower(regexp_replace(trim(e.canonical_name), '\s+', ' ', 'g')), '')
                      = ANY(p_names);
            ELSE
                RETURN QUERY SELECT e.id FROM public.entities e
                WHERE e.project_id = p_project AND e.tenant_id = p_tenant
                  AND e.entity_type = ANY(types) AND e.archived_at IS NULL
                  AND nullif(lower(regexp_replace(trim(e.canonical_name), '\s+', ' ', 'g')), '')
                      = ANY(p_names);
            END IF;
        END
        $fn$;
        REVOKE ALL ON FUNCTION
            public.lodge_entity_ids_by_name(uuid, uuid, text, text[]) FROM PUBLIC;
        DO $grants$ BEGIN
            IF to_regrole('lodge_app') IS NOT NULL THEN
                GRANT EXECUTE ON FUNCTION
                    public.lodge_entity_ids_by_name(uuid, uuid, text, text[]) TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.lodge_entity_ids_by_name(uuid, uuid, text, text[])")
