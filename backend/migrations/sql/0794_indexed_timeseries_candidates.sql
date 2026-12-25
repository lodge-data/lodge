-- The guard is volatile so its policy and privilege reads use a fresh snapshot.
-- It is private: only the definer of the public candidate probe may call it.
CREATE OR REPLACE FUNCTION lodge_private.indexed_timeseries_policy_valid() RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $guard$
DECLARE
    caller_name text := CASE current_setting('role') WHEN 'none' THEN session_user ELSE current_setting('role') END;
    caller_oid oid;
    fingerprint text;
BEGIN
    -- These are referenced later in separately planned statements. A future
    -- migration may remove them, in which case the ordinary query must run.
    IF to_regprocedure('public.lodge_has_access_principal()') IS NULL
       OR to_regprocedure('public.digest(bytea,text)') IS NULL
    THEN
        RETURN false;
    END IF;
    SELECT oid INTO caller_oid FROM pg_roles WHERE rolname = caller_name;
    IF caller_oid IS NULL OR NOT COALESCE(public.lodge_has_access_principal(), false)
       OR current_setting('row_security') <> 'on'
       OR NOT has_schema_privilege(caller_oid, 'public', 'USAGE')
       OR EXISTS (SELECT 1 FROM pg_roles WHERE oid = caller_oid AND (rolsuper OR rolbypassrls))
       OR EXISTS (
          SELECT 1 FROM (VALUES
            ('public.entity_timeseries_cache', 'source_ref_id'),
            ('public.entity_timeseries_cache', 'property_name'),
            ('public.entity_timeseries_cache', 'value_string'),
            ('public.entity_timeseries_cache', 'tenant_id'),
            ('public.entity_timeseries_cache', 'entity_id'),
            ('public.entity_timeseries_cache', 'access_tuple_id'),
            ('public.entity_timeseries_source_refs', 'id'),
            ('public.entity_timeseries_source_refs', 'project_id'),
            ('public.entity_timeseries_source_refs', 'tenant_id'),
            ('public.entity_timeseries_source_refs', 'entity_id'),
            ('public.principal_visible_tuples', 'tuple_id'),
            ('public.principal_visible_tuples', 'tenant_id'),
            ('public.principal_visible_tuples', 'project_id'),
            ('public.principal_visible_tuples', 'principal_kind'),
            ('public.principal_visible_tuples', 'principal_id'),
            ('public.projects', 'id'), ('public.projects', 'tenant_id')
          ) columns(table_name, column_name)
          LEFT JOIN pg_attribute attribute
            ON attribute.attrelid = to_regclass(columns.table_name)
           AND attribute.attname = columns.column_name
           AND attribute.attnum > 0 AND NOT attribute.attisdropped
          WHERE attribute.attnum IS NULL OR NOT COALESCE(
              has_column_privilege(caller_oid, attribute.attrelid, attribute.attnum, 'SELECT'), false)
       )
       OR EXISTS (
          SELECT 1 FROM (VALUES
            ('public.lodge_hidden_properties(text,uuid[])'),
            ('public.lodge_property_hidden_entities()'),
            ('public.lodge_access_held_ids(text)'),
            ('public.lodge_has_access_principal()')
          ) functions(signature)
          WHERE to_regprocedure(functions.signature) IS NULL OR NOT COALESCE(
              has_function_privilege(caller_oid, to_regprocedure(functions.signature), 'EXECUTE'), false)
       )
       OR NOT COALESCE(has_function_privilege(
           current_user, to_regprocedure('public.digest(bytea,text)'), 'EXECUTE'), false)
    THEN
        RETURN false;
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_class c WHERE c.oid IN (
          to_regclass('public.entity_timeseries_cache'),
          to_regclass('public.entity_timeseries_source_refs'),
          to_regclass('public.principal_visible_tuples'),
          to_regclass('public.projects')
        ) AND (NOT c.relrowsecurity OR c.relforcerowsecurity OR pg_has_role(caller_oid, c.relowner, 'USAGE'))
    ) THEN
        RETURN false;
    END IF;
    SELECT encode(public.digest(convert_to(
        string_agg(concat_ws('|', tablename, policyname, permissive, roles::text,
                            cmd, coalesce(qual, ''), coalesce(with_check, '')),
                   E'\n' ORDER BY tablename, policyname), 'UTF8'), 'sha256'), 'hex')
      INTO fingerprint FROM pg_policies
     WHERE schemaname = 'public'
       AND tablename IN ('entity_timeseries_cache', 'entity_timeseries_source_refs',
                         'principal_visible_tuples', 'projects')
       AND cmd IN ('SELECT', 'ALL');
    IF fingerprint IS DISTINCT FROM '40165688944cae971b62a58ea167d9fa8ccc10e3c4951ca171a70516235eac17' THEN
        RETURN false;
    END IF;
    RETURN true;
END
$guard$;
REVOKE ALL ON FUNCTION lodge_private.indexed_timeseries_policy_valid() FROM PUBLIC;

-- Return only caller-visible candidates, or an unavailable marker. The policy
-- digest covers all SELECT/ALL policies on the four protected relations. Review
-- the predicates below before changing it. Unknown policies fall back to RLS.
CREATE OR REPLACE FUNCTION public.lodge_indexed_timeseries_candidates(
    p_project uuid, p_tenant uuid, p_property text, p_values text[], p_limit integer
) RETURNS TABLE(usable boolean, source_ref_id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $function$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed'
       OR p_project IS NULL OR p_property IS NULL OR p_values IS NULL OR p_limit IS NULL
       OR cardinality(p_values) NOT BETWEEN 1 AND 8 OR p_limit NOT BETWEEN 1 AND 257
    THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
    -- Do not acquire locks for callers lacking the underlying read privileges.
    IF NOT COALESCE(lodge_private.indexed_timeseries_policy_valid(), false) THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
    -- The locks serialize policy DDL with the fresh guard and indexed read.
    PERFORM 1 FROM public.entity_timeseries_cache LIMIT 0;
    PERFORM 1 FROM public.entity_timeseries_source_refs LIMIT 0;
    PERFORM 1 FROM public.principal_visible_tuples LIMIT 0;
    PERFORM 1 FROM public.projects LIMIT 0;
    IF NOT COALESCE(lodge_private.indexed_timeseries_policy_valid(), false) THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
    RETURN QUERY
      SELECT true, cache.source_ref_id
      FROM public.entity_timeseries_cache cache
      JOIN public.entity_timeseries_source_refs source ON source.id = cache.source_ref_id
      WHERE source.project_id = p_project
        AND source.tenant_id IS NOT DISTINCT FROM p_tenant
        AND cache.property_name = p_property
        AND cache.value_string IS NOT NULL
        AND cache.value_string && p_values
        AND (tenant IS NULL OR source.tenant_id = tenant OR (
            source.tenant_id IS NULL AND EXISTS (
                SELECT 1 FROM public.projects project WHERE project.id = source.project_id
                  AND (project.tenant_id = tenant OR project.tenant_id IS NULL))))
        AND (source.entity_id IS NULL OR source.entity_id <> ALL (
            ARRAY(SELECT public.lodge_property_hidden_entities())))
        AND (tenant IS NULL OR cache.tenant_id = tenant)
        AND (cache.entity_id IS NULL OR cache.entity_id <> ALL (
            ARRAY(SELECT public.lodge_access_held_ids('entity'))))
        AND NOT EXISTS (
            SELECT 1 FROM public.lodge_hidden_properties('entity', ARRAY[cache.entity_id]) hidden
            WHERE hidden.property_name = cache.property_name)
        AND (cache.access_tuple_id IS NULL OR EXISTS (
            SELECT 1 FROM public.principal_visible_tuples visible
            WHERE visible.tuple_id = cache.access_tuple_id
              AND visible.principal_kind = current_setting('lodge.principal_kind', true)
              AND visible.principal_id = current_setting('lodge.principal_id', true)
              AND (visible.tenant_id IS NOT DISTINCT FROM tenant OR (
                  visible.tenant_id IS NULL AND EXISTS (
                      SELECT 1 FROM public.projects project WHERE project.id = visible.project_id
                        AND project.tenant_id IS NULL)))
        ))
      LIMIT p_limit;
    IF NOT FOUND THEN RETURN QUERY SELECT true, NULL::uuid; END IF;
END
$function$;
REVOKE ALL ON FUNCTION public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer) FROM PUBLIC;
DO $grant$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer) TO lodge_app;
    END IF;
END $grant$;
