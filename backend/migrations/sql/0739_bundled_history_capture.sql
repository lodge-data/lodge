CREATE OR REPLACE FUNCTION lodge_private.capture_history_graph_inputs(p_snapshot uuid, p_legacy boolean DEFAULT FALSE)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    saved record;
    source record;
    kind text;
    graph_key text;
    root_table text;
    root_relation text;
    ids uuid[];
    original_ids uuid[];
    requirements_sql text;
BEGIN
    SELECT id, project_id, tenant_id, project_branch_id, snapshot::jsonb AS payload INTO saved
    FROM public.ontology_operation_input_snapshots WHERE id=p_snapshot;
    IF NOT FOUND THEN RETURN; END IF;
    -- Register only legacy copied references before taking the graph lock.
    -- Their physical identity must survive deletion, including open families
    -- that migration 0688 intentionally left lazy.
    FOR kind, graph_key IN SELECT * FROM (VALUES ('entity', 'entities'), ('relationship', 'relationships')) kinds(kind, key)
    LOOP
        IF NOT saved.payload ? graph_key THEN CONTINUE; END IF;
        IF jsonb_typeof(saved.payload->graph_key) <> 'array' THEN
            RAISE EXCEPTION 'invalid history graph input' USING ERRCODE='23514';
        END IF;
        IF EXISTS (SELECT 1 FROM jsonb_array_elements(saved.payload->graph_key) entry WHERE entry->>'id' IS NULL) THEN
            RAISE EXCEPTION 'invalid history graph input' USING ERRCODE='23514';
        END IF;
        SELECT array_agg(DISTINCT (entry->>'id')::uuid) INTO original_ids
        FROM jsonb_array_elements(saved.payload->graph_key) entry;
        SELECT array_agg(access_source_id) INTO ids
        FROM lodge_private.history_graph_access_ids(saved.id, kind, original_ids);
        FOR source IN SELECT DISTINCT c.resource_id FROM public.project_branch_changes c
            WHERE c.project_id=saved.project_id AND c.resource_kind=kind AND c.resource_id=ANY(ids)
                AND c.resource_id<>c.logical_resource_id AND NOT EXISTS (
                    SELECT 1 FROM lodge_private.asset_access_instances i
                    WHERE i.project_id=saved.project_id AND i.asset_kind=kind AND i.asset_id=c.resource_id
                ) ORDER BY c.resource_id
        LOOP
            PERFORM lodge_private.register_logical_asset_access(saved.project_id, kind, source.resource_id);
        END LOOP;
    END LOOP;
    FOR kind, graph_key, root_table IN SELECT * FROM (VALUES
        ('entity', 'entities', 'entities'),
        ('relationship', 'relationships', 'entity_relationships')
    ) kinds(kind, key, table_name) LOOP
        IF NOT saved.payload ? graph_key THEN CONTINUE; END IF;
        IF jsonb_typeof(saved.payload->graph_key) <> 'array' THEN
            RAISE EXCEPTION 'invalid history graph input' USING ERRCODE='23514';
        END IF;
        IF EXISTS (SELECT 1 FROM jsonb_array_elements(saved.payload->graph_key) entry
            WHERE entry->>'id' IS NULL) THEN
            RAISE EXCEPTION 'invalid history graph input' USING ERRCODE='23514';
        END IF;
        SELECT array_agg(DISTINCT (entry->>'id')::uuid) INTO original_ids
        FROM jsonb_array_elements(saved.payload->graph_key) entry;
        SELECT array_agg(access_source_id) INTO ids
        FROM lodge_private.history_graph_access_ids(saved.id, kind, original_ids);
        IF ids IS NULL THEN CONTINUE; END IF;
        -- Wait for writers of these sources (and their branch copies) to commit,
        -- and hold later writers until this capture is visible to them.
        PERFORM lodge_private.lock_history_source_rows(kind, ids || ARRAY(
            SELECT b.asset_id FROM lodge_private.asset_access_instances a
            JOIN lodge_private.asset_access_instances b ON b.project_id=a.project_id
                AND b.asset_kind=a.asset_kind AND b.logical_asset_id=a.logical_asset_id
            WHERE a.project_id=saved.project_id AND a.asset_kind=kind AND a.asset_id=ANY(ids)
        ));
        root_relation := CASE WHEN kind='relationship' THEN format(
            'lodge_private.history_relationship_sources($2,$1,%L::uuid)', saved.project_branch_id)
            ELSE format('public.%I', root_table) END;
        requirements_sql := format('SELECT id, access_tuple_id FROM %s WHERE id=ANY($1)', root_relation);
        FOR source IN SELECT * FROM lodge_private.history_payload_sources(kind) LOOP
            requirements_sql := requirements_sql || format(
                ' UNION ALL SELECT %I AS id, access_tuple_id FROM public.%I WHERE %I=ANY($1)',
                source.parent_column, source.table_name, source.parent_column
            );
        END LOOP;
        EXECUTE format(
            'INSERT INTO lodge_private.history_graph_inputs '
            '(snapshot_id, project_id, source_kind, source_id, access_source_id, source_tuple_id, source_resolved) '
            'SELECT $4, $2, $5, refs.source_id, refs.access_source_id, '
            'CASE WHEN r.project_id=$2 AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM $3) '
            'THEN public.lodge_combine_access_tuples($2, array_agg(DISTINCT req.access_tuple_id)) END, '
            'COALESCE(r.project_id=$2 AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM $3), FALSE) '
            'FROM lodge_private.history_graph_access_ids($4, $5, $6) refs '
            'LEFT JOIN %s r ON r.id=refs.access_source_id '
            'LEFT JOIN (%s) req ON req.id=refs.access_source_id '
            'GROUP BY refs.source_id, refs.access_source_id, r.project_id, r.tenant_id '
            'ON CONFLICT (snapshot_id, source_kind, source_id) DO UPDATE SET '
            'source_tuple_id=public.lodge_combine_access_tuples($2, ARRAY['
            'history_graph_inputs.source_tuple_id, EXCLUDED.source_tuple_id]), '
            'source_resolved=history_graph_inputs.source_resolved AND EXCLUDED.source_resolved',
            root_relation, requirements_sql
        ) USING ids, saved.project_id, saved.tenant_id, saved.id, kind, original_ids;
    END LOOP;
    IF NOT p_legacy AND EXISTS (SELECT 1 FROM lodge_private.history_graph_inputs
        WHERE snapshot_id=saved.id AND NOT source_resolved) THEN
        RAISE EXCEPTION 'history graph input is unavailable' USING ERRCODE='23514';
    END IF;
    UPDATE public.ontology_operation_input_snapshots h SET
        own_access_tuple_id=public.lodge_combine_access_tuples(h.project_id, ARRAY[h.own_access_tuple_id] ||
            ARRAY(SELECT source_tuple_id FROM lodge_private.history_graph_inputs WHERE snapshot_id=h.id)),
        access_tuple_id=public.lodge_combine_access_tuples(h.project_id, ARRAY[h.own_access_tuple_id] ||
            ARRAY(SELECT source_tuple_id FROM lodge_private.history_graph_inputs WHERE snapshot_id=h.id)),
        access_parent_resolved=h.access_parent_resolved AND NOT EXISTS (
            SELECT 1 FROM lodge_private.history_graph_inputs WHERE snapshot_id=h.id AND NOT source_resolved
        )
    WHERE h.id=saved.id;
END
$fn$;
