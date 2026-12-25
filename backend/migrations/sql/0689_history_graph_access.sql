CREATE TABLE IF NOT EXISTS lodge_private.history_graph_inputs (
    snapshot_id uuid NOT NULL REFERENCES public.ontology_operation_input_snapshots(id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    source_kind text NOT NULL,
    source_id uuid NOT NULL,
    access_source_id uuid NOT NULL,
    source_tuple_id uuid REFERENCES public.access_tuples(id) DEFERRABLE INITIALLY DEFERRED,
    source_resolved boolean NOT NULL,
    PRIMARY KEY (snapshot_id, source_kind, source_id)
);
CREATE INDEX IF NOT EXISTS ix_history_graph_inputs_source
ON lodge_private.history_graph_inputs(source_kind, access_source_id);
ALTER TABLE lodge_private.history_graph_inputs ENABLE ROW LEVEL SECURITY;
CREATE INDEX IF NOT EXISTS ix_asset_access_instances_asset
ON lodge_private.asset_access_instances(asset_kind, asset_id);
CREATE INDEX IF NOT EXISTS ix_history_graph_inputs_project ON lodge_private.history_graph_inputs(project_id);
CREATE INDEX IF NOT EXISTS ix_history_graph_inputs_tuple ON lodge_private.history_graph_inputs(source_tuple_id)
WHERE source_tuple_id IS NOT NULL;

CREATE OR REPLACE FUNCTION lodge_private.history_graph_access_ids(
    p_snapshot uuid, p_kind text, p_ids uuid[]
) RETURNS TABLE(source_id uuid, access_source_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT ref.id, COALESCE(i.access_source_id, ref.id) FROM unnest(p_ids) ref(id)
    LEFT JOIN lodge_private.history_graph_inputs i ON i.snapshot_id=p_snapshot
        AND i.source_kind=p_kind AND i.source_id=ref.id
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.history_graph_inputs_resolved(p_kind text, p_id uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT p_kind <> 'ontology_operation' OR NOT EXISTS (
        SELECT 1 FROM public.ontology_operation_input_snapshots s
        JOIN lodge_private.history_graph_inputs i ON i.snapshot_id=s.id
        WHERE s.operation_run_id=p_id AND NOT i.source_resolved
    )
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.capture_history_graph_inputs(p_snapshot uuid, p_legacy boolean DEFAULT FALSE)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    saved record;
    source record;
    kind text;
    graph_key text;
    root_table text;
    ids uuid[];
    original_ids uuid[];
    requirements_sql text;
BEGIN
    SELECT id, project_id, tenant_id, snapshot::jsonb AS payload INTO saved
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
        requirements_sql := format('SELECT id, access_tuple_id FROM public.%I WHERE id=ANY($1)', root_table);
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
            'LEFT JOIN public.%I r ON r.id=refs.access_source_id '
            'LEFT JOIN (%s) req ON req.id=refs.access_source_id '
            'GROUP BY refs.source_id, refs.access_source_id, r.project_id, r.tenant_id '
            'ON CONFLICT (snapshot_id, source_kind, source_id) DO UPDATE SET '
            'source_tuple_id=public.lodge_combine_access_tuples($2, ARRAY['
            'history_graph_inputs.source_tuple_id, EXCLUDED.source_tuple_id]), '
            'source_resolved=history_graph_inputs.source_resolved AND EXCLUDED.source_resolved',
            root_table, requirements_sql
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

CREATE OR REPLACE FUNCTION lodge_private.capture_history_graph_input_trigger() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.capture_history_graph_inputs(NEW.id);
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.refresh_history_graph_inputs(
    p_kind text, p_id uuid, p_extra uuid[] DEFAULT NULL, p_project uuid DEFAULT NULL,
    p_unavailable boolean DEFAULT FALSE
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    source_found boolean;
    source_ids uuid[] := ARRAY[p_id];
    logical_id uuid;
BEGIN
    IF p_kind NOT IN ('entity', 'relationship') THEN RETURN; END IF;
    -- Nearly every write touches a source no saved graph read. The caller holds
    -- the source row, so a capture of it is either committed and visible here or
    -- still waiting for that row; answer from the indexes before anything else.
    IF NOT EXISTS (SELECT 1 FROM lodge_private.history_graph_inputs
            WHERE source_kind=p_kind AND access_source_id=p_id)
        AND NOT EXISTS (SELECT 1 FROM lodge_private.asset_access_instances a
            JOIN lodge_private.asset_access_instances b ON b.project_id=a.project_id
                AND b.asset_kind=a.asset_kind AND b.logical_asset_id=a.logical_asset_id
            JOIN lodge_private.history_graph_inputs i ON i.source_kind=b.asset_kind
                AND i.access_source_id=b.asset_id
            WHERE a.asset_kind=p_kind AND a.asset_id=p_id) THEN
        RETURN;
    END IF;
    IF p_project IS NULL THEN
        SELECT * INTO source FROM lodge_private.history_source_state(p_kind, p_id);
        IF NOT FOUND THEN RETURN; END IF;
        p_project := source.project_id;
    END IF;
    SELECT logical_asset_id INTO logical_id FROM lodge_private.asset_access_instances
    WHERE project_id=p_project AND asset_kind=p_kind AND asset_id=p_id;
    IF logical_id IS NOT NULL THEN
        source_ids := source_ids || ARRAY(SELECT asset_id FROM lodge_private.asset_access_instances
            WHERE project_id=p_project AND asset_kind=p_kind AND logical_asset_id=logical_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM lodge_private.history_graph_inputs
        WHERE source_kind=p_kind AND access_source_id=ANY(source_ids)) THEN RETURN; END IF;
    SELECT * INTO source FROM lodge_private.history_source_state(p_kind, p_id);
    source_found := FOUND;
    IF NOT source_found THEN
        SELECT NULL::uuid AS project_id, NULL::uuid AS payload_requirement INTO source;
    END IF;
    WITH updated AS (
        UPDATE lodge_private.history_graph_inputs i SET source_tuple_id=
            public.lodge_combine_access_tuples(i.project_id, ARRAY[i.source_tuple_id] || p_extra ||
                CASE WHEN source.project_id=i.project_id THEN ARRAY[source.payload_requirement] ELSE ARRAY[]::uuid[] END),
            source_resolved=i.source_resolved AND NOT p_unavailable
                AND (NOT source_found OR source.project_id=i.project_id)
        WHERE i.source_kind=p_kind AND i.access_source_id=ANY(source_ids) AND i.project_id=p_project
        RETURNING snapshot_id, source_tuple_id, source_resolved
    ), grouped AS (
        SELECT snapshot_id, array_agg(source_tuple_id) AS requirements, bool_and(source_resolved) AS resolved
        FROM updated GROUP BY snapshot_id
    )
    UPDATE public.ontology_operation_input_snapshots h SET
        own_access_tuple_id=public.lodge_combine_access_tuples(h.project_id, ARRAY[h.own_access_tuple_id] || x.requirements),
        access_tuple_id=public.lodge_combine_access_tuples(h.project_id, ARRAY[h.own_access_tuple_id] || x.requirements),
        access_parent_resolved=h.access_parent_resolved AND x.resolved
    FROM grouped x WHERE h.id=x.snapshot_id;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.move_history_graph_input_source(
    p_kind text, p_old uuid, p_new uuid, p_project uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    UPDATE lodge_private.history_graph_inputs SET access_source_id=p_new
    WHERE project_id=p_project AND source_kind=p_kind AND access_source_id=p_old;
END
$fn$;

REVOKE ALL ON ALL TABLES IN SCHEMA lodge_private FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
