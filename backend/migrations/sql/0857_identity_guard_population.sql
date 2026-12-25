-- Compare an RLS-filtered population with the actual population. Return only
-- completeness; never expose hidden identities or their properties.
CREATE FUNCTION lodge_identity_population_complete(
    p_project uuid, p_type text, p_visible uuid[], p_branch uuid
) RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NOT public.lodge_has_access_principal() OR p_type IS NULL OR p_visible IS NULL
       OR NOT EXISTS (
           SELECT 1 FROM public.projects p WHERE p.id = p_project
             AND (p.tenant_id IS NULL OR
                  p.tenant_id = nullif(current_setting('lodge.tenant_id', true), '')::uuid)
       ) THEN
        RETURN false;
    END IF;
    RETURN NOT EXISTS (
        SELECT 1 FROM public.entities e
        WHERE e.project_id = p_project AND e.entity_type = p_type
          AND e.archived_at IS NULL AND __ENTITY_SCOPE__
          AND NOT (e.id = ANY(array_remove(p_visible, NULL)))
    );
END
$fn$;
REVOKE ALL ON FUNCTION lodge_identity_population_complete(uuid,text,uuid[],uuid) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_identity_population_complete(uuid,text,uuid[],uuid)
            TO lodge_app;
    END IF;
END
$grants$;
