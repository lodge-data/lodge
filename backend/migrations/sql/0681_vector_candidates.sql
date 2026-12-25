-- Return only authorized identifiers. Content still comes from the caller's
-- policed table; the privileged scan preserves the vector index plan.
CREATE FUNCTION lodge_vector_candidate_ids(
    p_collection text, p_embedding vector, p_filters jsonb, p_namespaces text[], p_limit integer
) RETURNS SETOF text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    visible uuid[];
    caller_role text := CASE current_setting('role')
        WHEN 'none' THEN session_user ELSE current_setting('role') END;
    privileged boolean;
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
BEGIN
    IF p_collection !~ '^[a-z_][a-z0-9_]{0,48}$' OR NOT EXISTS (
        SELECT 1 FROM public.vector_access_collections WHERE table_name = p_collection
    ) THEN
        RAISE EXCEPTION 'unavailable vector collection' USING ERRCODE = '22023';
    END IF;
    IF p_limit IS NULL OR p_limit < 1 OR p_embedding IS NULL
       OR p_filters IS NULL OR jsonb_typeof(p_filters) <> 'object'
       OR NOT (p_filters ? 'project_id' OR p_filters ? 'tenant_id')
       OR p_namespaces IS NULL OR cardinality(p_namespaces) = 0 THEN
        RAISE EXCEPTION 'invalid scoped vector search' USING ERRCODE = '22023';
    END IF;
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE') INTO privileged
    FROM pg_roles r JOIN pg_class c ON c.oid = to_regclass(format('public.%I', p_collection))
    WHERE r.rolname = caller_role;
    IF NOT privileged AND NOT public.lodge_has_access_principal() THEN
        RETURN;
    END IF;
    SELECT ARRAY(
        SELECT tuple_id FROM public.principal_visible_tuples
        WHERE (tenant_id IS NOT DISTINCT FROM tenant OR (tenant_id IS NULL AND project_id IN (
            SELECT id FROM public.projects WHERE tenant_id IS NULL
        )))
          AND principal_kind = NULLIF(current_setting('lodge.principal_kind', true), '')
          AND principal_id = NULLIF(current_setting('lodge.principal_id', true), '')
    ) INTO visible;
    RETURN QUERY EXECUTE format(
        'SELECT id FROM public.%I WHERE access_source_valid '
        'AND ($5 OR (($6 IS NULL OR tenant_id IS NOT DISTINCT FROM $6 '
        'OR (tenant_id IS NULL AND project_id IN (SELECT id FROM public.projects WHERE tenant_id IS NULL))) '
        'AND (access_tuple_id IS NULL OR access_tuple_id = ANY($7)))) '
        'AND metadata @> $2 '
        'AND metadata->>''branch_namespace'' = ANY($3) '
        'ORDER BY embedding <=> $1 LIMIT $4', p_collection
    ) USING p_embedding, p_filters, p_namespaces, p_limit, privileged, tenant, visible;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_vector_candidate_ids(text, vector, jsonb, text[], integer) FROM PUBLIC;
