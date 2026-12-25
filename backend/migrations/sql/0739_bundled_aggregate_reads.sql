-- Result reads revalidate the same canonical relationship revision the worker
-- scanned, including every Main bundle observation. Existing physical-source
-- evidence remains valid through its unchanged row representation.
DO $manifest$
DECLARE definition text; before text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.aggregate_manifest_current(uuid,jsonb)'::regprocedure);
    before:=$old$EXECUTE format('SELECT to_jsonb(t) FROM public.%I t WHERE t.id=$1 AND t.project_id=$2',table_name)
            INTO root USING identifier,p_project;$old$;
    IF position(before in definition)=0 THEN
        RAISE EXCEPTION 'Aggregate manifest source inventory changed';
    END IF;
    EXECUTE replace(definition,before,$new$IF item->>'kind'='relationship' AND item ? 'bundle_observations' THEN
            root:=lodge_private.aggregate_relationship_record(p_project,identifier);
            IF lodge_private.aggregate_relationship_bundles(p_project,identifier)
                IS DISTINCT FROM item->'bundle_observations' THEN RETURN false; END IF;
        ELSE
            EXECUTE format('SELECT to_jsonb(t) FROM public.%I t WHERE t.id=$1 AND t.project_id=$2',table_name)
                INTO root USING identifier,p_project;
        END IF;$new$);
END
$manifest$;

-- Approval inventories the same effective requirement for a bundled source;
-- the existing rule receipt and caller-read checks remain at this boundary.
DO $requirements$
DECLARE definition text; before text;
BEGIN
    definition:=pg_get_functiondef('public.lodge_aggregate_source_requirements(uuid,uuid,text,uuid)'::regprocedure);
    before:=$old$EXECUTE format('SELECT project_id,tenant_id,access_tuple_id FROM public.%I WHERE id=$1',root_table)
        INTO root USING p_id;$old$;
    IF position(before in definition)=0 THEN
        RAISE EXCEPTION 'Aggregate requirement source inventory changed';
    END IF;
    EXECUTE replace(definition,before,$new$IF p_kind='relationship' THEN
        SELECT project_id,tenant_id,access_tuple_id INTO root
        FROM lodge_private.history_relationship_sources(p_project,ARRAY[p_id],NULL);
    ELSE
        EXECUTE format('SELECT project_id,tenant_id,access_tuple_id FROM public.%I WHERE id=$1',root_table)
            INTO root USING p_id;
    END IF;$new$);
END
$requirements$;
