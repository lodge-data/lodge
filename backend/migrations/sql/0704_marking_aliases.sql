CREATE FUNCTION lodge_private.marking_key_aliases(p_project uuid,p_ids text[])
RETURNS TABLE(requested_id text,key_id uuid) LANGUAGE sql STABLE SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH requested AS (SELECT value,CASE WHEN value ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        THEN value::uuid END AS id FROM unnest(p_ids) value)
    SELECT r.value,CASE WHEN canonical.id IS NOT NULL AND legacy.column_key IS NOT NULL
        AND canonical.id<>legacy.column_key THEN NULL ELSE coalesce(legacy.column_key,canonical.id) END
    FROM requested r LEFT JOIN public.access_keys canonical ON canonical.id=r.id AND canonical.project_id=p_project
        AND EXISTS(SELECT 1 FROM public.access_dimensions d WHERE d.id=canonical.dimension_id AND d.kind='marking')
    LEFT JOIN lodge_private.legacy_marking_keys legacy ON legacy.project_id=p_project AND legacy.marking_id=r.id
$fn$;

CREATE FUNCTION lodge_private.canonical_marking_ids(p_project uuid,p_ids uuid[]) RETURNS uuid[]
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE result uuid[];
BEGIN
    IF p_ids IS NULL OR EXISTS(SELECT 1 FROM lodge_private.marking_key_aliases(p_project,p_ids::text[]) WHERE key_id IS NULL) THEN
        RAISE EXCEPTION 'Column marking has no same-project canonical key' USING ERRCODE='42501';
    END IF;
    SELECT coalesce(array_agg(key_id),'{}'::uuid[]) INTO result
    FROM lodge_private.marking_key_aliases(p_project,p_ids::text[]);
    RETURN result;
END
$fn$;

CREATE FUNCTION lodge_table_marking_keys(p_project uuid,p_table uuid,p_ids uuid[]) RETURNS uuid[]
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.data_tables WHERE id=p_table AND project_id=p_project) THEN
        RAISE EXCEPTION 'Table is unavailable' USING ERRCODE='42501';
    END IF;
    PERFORM public.lodge_admitted_tuple_evidence(p_project,'datatable',p_table,'read','{}'::text[]);
    RETURN lodge_private.canonical_marking_ids(p_project,p_ids);
END
$fn$;

CREATE FUNCTION lodge_table_marking_key_map(p_requests jsonb)
RETURNS TABLE(table_id uuid,requested_id text,key_id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE item jsonb; project uuid; target uuid; ids text[];
BEGIN
    IF jsonb_typeof(p_requests)<>'array' OR jsonb_array_length(p_requests)>500 THEN
        RAISE EXCEPTION 'Invalid marking metadata batch' USING ERRCODE='22023';
    END IF;
    FOR item IN SELECT value FROM jsonb_array_elements(p_requests) LOOP
        project:=(item->>'project_id')::uuid; target:=(item->>'table_id')::uuid;
        IF jsonb_typeof(item->'markings')<>'array' OR jsonb_array_length(item->'markings')>50000 THEN
            RAISE EXCEPTION 'Invalid marking metadata batch' USING ERRCODE='22023';
        END IF;
        SELECT coalesce(array_agg(value),'{}'::text[]) INTO ids FROM jsonb_array_elements_text(item->'markings');
        BEGIN
            IF NOT EXISTS(SELECT 1 FROM public.data_tables WHERE id=target AND project_id=project) THEN
                RAISE EXCEPTION 'Table is unavailable' USING ERRCODE='42501';
            END IF;
            PERFORM public.lodge_admitted_tuple_evidence(project,'datatable',target,'read','{}'::text[]);
            RETURN QUERY SELECT target,m.requested_id,m.key_id FROM lodge_private.marking_key_aliases(project,ids) m;
        EXCEPTION WHEN insufficient_privilege THEN
            RETURN QUERY SELECT target,id,NULL::uuid FROM unnest(ids) id;
        END;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_key_aliases(uuid,text[]),
    lodge_private.canonical_marking_ids(uuid,uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_table_marking_keys(uuid,uuid,uuid[]),lodge_table_marking_key_map(jsonb) FROM PUBLIC;
DO $grant$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_table_marking_keys(uuid,uuid,uuid[]),lodge_table_marking_key_map(jsonb) TO lodge_app;
    END IF;
END
$grant$;
