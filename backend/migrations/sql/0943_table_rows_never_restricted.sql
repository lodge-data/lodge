-- True when no copy of these tables ever stored a row restriction and no row
-- rule covers them now, so only table and column restrictions can apply to any
-- row they hold or once held. The whole history counts: an append saves only its
-- own columns, so the latest schema can omit a restriction older rows carry.
-- Files attached by disaster recovery are unproven, because their saved columns
-- come from an operator's manifest. Anything unreadable or malformed is false.
CREATE FUNCTION lodge_table_rows_never_restricted(p_project uuid,p_tables uuid[]) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH family AS MATERIALIZED (
        SELECT unnest(lodge_private.access_family_ids(ARRAY[p_project],'datatable',p_tables))::uuid AS id
    )
    SELECT coalesce(cardinality(p_tables),0)>0
        AND NOT EXISTS(SELECT 1 FROM unnest(p_tables) wanted(id) WHERE NOT EXISTS(
            SELECT 1 FROM public.data_tables t WHERE t.id=wanted.id AND t.project_id=p_project
              AND lodge_private.history_caller_can_read(t.project_id,t.tenant_id,t.access_tuple_id)))
        AND NOT EXISTS(SELECT 1 FROM public.data_tables t WHERE t.id IN (SELECT id FROM family)
            AND (t.row_authentication_required
              OR t.columns::jsonb @> '[{"name":"__lodge_access_tuple"}]'::jsonb))
        AND NOT EXISTS(SELECT 1 FROM lodge_private.table_row_rule_targets r
            WHERE r.table_id IN (SELECT id FROM family))
        AND NOT EXISTS(SELECT 1 FROM public.access_rules r WHERE r.project_id=p_project AND r.enabled
            AND r.kind='classification' AND r.definition->>'target'='table_rows'
            AND r.definition->>'table_id' IN (SELECT id::text FROM family))
        AND NOT EXISTS(SELECT 1 FROM public.data_table_transactions x
            WHERE x.datatable_id IN (SELECT id FROM family)
              AND (jsonb_typeof(x.schema_snapshot)<>'array'
                OR x.schema_snapshot @> '[{"name":"__lodge_access_tuple"}]'::jsonb
                OR x.schema_snapshot @> '[{"name":"__lodge_access_sources"}]'::jsonb))
        AND NOT EXISTS(SELECT 1 FROM public.data_table_files f
            WHERE f.datatable_id IN (SELECT id FROM family)
              AND (coalesce(f.metadata_json->'access'->'tuples','[]'::jsonb)<>'[]'::jsonb
                OR f.metadata_json ? 'recovered'))
$fn$;
REVOKE ALL ON FUNCTION lodge_table_rows_never_restricted(uuid,uuid[]) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_table_rows_never_restricted(uuid,uuid[]) TO lodge_app;
END IF; END $grant$;
