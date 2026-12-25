-- The index sees the text predicate before the outer, policed content read.
-- Never return an identifier whose record or search term the caller cannot read.
CREATE FUNCTION lodge_entity_search_candidate_ids(p_project uuid, p_pattern text)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    project_tenant uuid;
    visible uuid[];
    privileged boolean;
    caller_role text := CASE current_setting('role')
        WHEN 'none' THEN session_user ELSE current_setting('role') END;
BEGIN
    IF p_project IS NULL OR p_pattern IS NULL THEN
        RAISE EXCEPTION 'scoped search requires a project and pattern' USING ERRCODE = '22023';
    END IF;
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE') INTO privileged
    FROM pg_roles r JOIN pg_class c ON c.oid = 'public.entities'::regclass
    WHERE r.rolname = caller_role;
    IF NOT privileged AND NOT public.lodge_has_access_principal() THEN
        RETURN;
    END IF;
    IF NOT privileged AND tenant IS NOT NULL
       AND project_tenant IS NOT NULL AND project_tenant IS DISTINCT FROM tenant THEN
        RETURN;
    END IF;
    SELECT ARRAY(
        SELECT tuple_id FROM public.principal_visible_tuples
        WHERE project_id = p_project
          AND tenant_id IS NOT DISTINCT FROM project_tenant
          AND (project_tenant IS NULL OR project_tenant IS NOT DISTINCT FROM tenant)
          AND principal_kind = NULLIF(current_setting('lodge.principal_kind', true), '')
          AND principal_id = NULLIF(current_setting('lodge.principal_id', true), '')
    ) INTO visible;
    RETURN QUERY
    SELECT DISTINCT search.entity_id
    FROM public.entity_search_terms search
    JOIN public.entities entity ON entity.id = search.entity_id
    WHERE search.project_id = p_project AND entity.project_id = p_project
      AND search.archived_at IS NULL
      AND lower(search.search_text) ILIKE p_pattern ESCAPE '\'
      AND (privileged OR (
          (tenant IS NULL OR search.tenant_id = tenant
           OR (search.tenant_id IS NULL AND (project_tenant IS NULL OR project_tenant = tenant)))
          AND (tenant IS NULL OR entity.tenant_id = tenant
               OR (entity.tenant_id IS NULL AND (project_tenant IS NULL OR project_tenant = tenant)))
          AND (search.access_tuple_id IS NULL OR search.access_tuple_id = ANY(visible))
          AND (entity.access_tuple_id IS NULL OR entity.access_tuple_id = ANY(visible))
      ));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_entity_search_candidate_ids(uuid, text) FROM PUBLIC;
