-- Whether the caller may see every record of a project for one operation
-- without a per-record check: cleared for every access tuple in the project,
-- no classification rule for the operation is still being applied, and no
-- record of the project is held for the operation. Any doubt answers false and
-- the caller is judged record by record.
CREATE FUNCTION public.lodge_project_operation_cleared(p_project uuid, p_operation text)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_operation IS NULL OR p_operation NOT IN ('read','write','export','embed','agent','aggregate') THEN
        RAISE EXCEPTION 'unsupported access operation' USING ERRCODE = '23514';
    END IF;
    RETURN public.lodge_project_unrestricted_access(p_project)
        AND NOT EXISTS (
            SELECT 1 FROM public.access_rules r WHERE r.project_id = p_project
              AND r.enabled AND r.kind = 'classification' AND r.applied_version <> r.version
              AND coalesce(r.definition->>'target', 'record') = 'record'
              AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? p_operation))
        AND NOT EXISTS (
            SELECT 1 FROM lodge_private.access_record_holds h
            WHERE h.project_id = p_project AND p_operation = ANY(h.operations));
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_project_operation_cleared(uuid, text) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_project_operation_cleared(uuid, text) TO lodge_app;
    END IF;
END
$grants$;
