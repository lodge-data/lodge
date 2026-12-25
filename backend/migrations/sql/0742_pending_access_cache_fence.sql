-- A transient hold can hide content before the first immutable tuple exists.
-- Keep the public boolean's tenant boundary and index-bounded project probes.
CREATE OR REPLACE FUNCTION lodge_project_has_access_tuples(p_project uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    project_tenant uuid;
BEGIN
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND OR (tenant IS NOT NULL AND project_tenant IS NOT NULL
                     AND project_tenant IS DISTINCT FROM tenant) THEN
        RETURN false;
    END IF;
    RETURN EXISTS (SELECT 1 FROM public.access_tuples t WHERE t.project_id = p_project)
        OR EXISTS (SELECT 1 FROM public.access_rules r WHERE r.project_id = p_project
                   AND r.enabled AND r.kind = 'classification')
        OR EXISTS (SELECT 1 FROM lodge_private.access_record_holds h
                   WHERE h.project_id = p_project);
END
$fn$;
