CREATE OR REPLACE FUNCTION lodge_private.history_payload_sources(p_kind text DEFAULT NULL)
RETURNS TABLE(asset_kind text, table_name text, parent_column text)
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
    SELECT * FROM (VALUES
        ('entity', 'entity_identifier_claims', 'entity_id'),
        ('entity', 'ontology_property_values', 'entity_id'),
        ('entity', 'ontology_property_provenance', 'entity_id'),
        ('entity', 'entity_timeseries_observations', 'entity_id'),
        ('entity', 'entity_timeseries_cache', 'entity_id'),
        ('entity', 'entity_search_terms', 'entity_id'),
        ('entity', 'entity_profiles', 'entity_id'),
        ('entity', 'entity_geo_positions', 'entity_id'),
        ('entity', 'entity_brief_snapshots', 'entity_id'),
        ('entity', 'entity_embeddings', 'entity_id'),
        ('relationship', 'ontology_property_values', 'relationship_id'),
        ('relationship', 'ontology_property_provenance', 'relationship_id'),
        ('document', 'document_chunks', 'document_id'),
        ('document', 'document_elements', 'document_id'),
        ('network_workspace', 'network_workspace_entities', 'workspace_id'),
        ('network_graph_projection', 'network_graph_projection_nodes', 'projection_id'),
        ('network_graph_projection', 'network_graph_projection_edges', 'projection_id')
    ) sources(kind, name, parent)
    WHERE p_kind IS NULL OR kind = p_kind
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.history_payload_requirement(
    p_project uuid, p_kind text, p_id uuid, p_root uuid
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    requirements uuid[] := ARRAY[p_root];
    child_requirements uuid[];
BEGIN
    IF p_project IS NULL THEN
        RETURN NULL;
    END IF;
    IF p_kind = 'ontology_operation' THEN
        SELECT array_agg(DISTINCT i.source_tuple_id) INTO child_requirements
        FROM lodge_private.history_graph_inputs i
        JOIN public.ontology_operation_input_snapshots s ON s.id=i.snapshot_id
        WHERE s.operation_run_id=p_id;
        requirements := requirements || COALESCE(child_requirements, ARRAY[]::uuid[]);
    END IF;
    FOR source IN SELECT * FROM lodge_private.history_payload_sources(p_kind) LOOP
        EXECUTE format(
            'SELECT array_agg(DISTINCT access_tuple_id) FROM public.%I '
            'WHERE %I = $1 AND access_tuple_id IS NOT NULL', source.table_name, source.parent_column
        ) INTO child_requirements USING p_id;
        requirements := requirements || COALESCE(child_requirements, ARRAY[]::uuid[]);
    END LOOP;
    RETURN public.lodge_combine_access_tuples(p_project, requirements);
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.propagate_history_payload_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    affected record;
    changed_rows text;
    assets uuid[];
BEGIN
    FOR source IN SELECT * FROM lodge_private.history_payload_sources()
        WHERE table_name = TG_TABLE_NAME
    LOOP
        IF TG_OP = 'INSERT' THEN
            changed_rows := format('SELECT %I AS asset, access_tuple_id FROM new_content', source.parent_column);
        ELSIF TG_OP = 'DELETE' THEN
            changed_rows := format('SELECT %I AS asset, access_tuple_id FROM old_content', source.parent_column);
        ELSE
            changed_rows := format(
                '(SELECT %1$I AS asset, access_tuple_id FROM old_content '
                'EXCEPT SELECT %1$I AS asset, access_tuple_id FROM new_content) '
                'UNION ALL (SELECT %1$I AS asset, access_tuple_id FROM new_content '
                'EXCEPT SELECT %1$I AS asset, access_tuple_id FROM old_content)',
                source.parent_column
            );
        END IF;
        EXECUTE 'SELECT array_agg(DISTINCT asset ORDER BY asset) FROM (' || changed_rows || ') changed '
            'WHERE asset IS NOT NULL' INTO assets;
        IF assets IS NULL THEN CONTINUE; END IF;
        -- A history capture locks its source rows before collecting their content
        -- and reading requirements. Inserts already hold the parent through their
        -- foreign key; updates, deletes (a deleted child would otherwise drop the
        -- requirement of content already collected) and tables without a foreign
        -- key take the same key-share lock here, before checking which parents
        -- have saved history.
        EXECUTE format(
            'SELECT 1 FROM public.%I WHERE id = ANY($1) ORDER BY id FOR KEY SHARE',
            lodge_private.access_asset_table(source.asset_kind)
        ) USING assets;
        FOR affected IN EXECUTE
            'SELECT asset, array_agg(DISTINCT access_tuple_id) AS requirements FROM (' || changed_rows || ') changed '
            'WHERE asset IS NOT NULL AND (EXISTS (SELECT 1 FROM lodge_private.history_access_sources s '
            'WHERE s.asset_kind = $1 AND s.asset_id = changed.asset) '
            'OR EXISTS (SELECT 1 FROM lodge_private.history_graph_inputs i '
            'WHERE i.source_kind = $1 AND i.access_source_id = changed.asset) '
            'OR EXISTS (SELECT 1 FROM lodge_private.asset_access_instances a '
            'JOIN lodge_private.asset_access_instances b ON b.project_id = a.project_id '
            'AND b.asset_kind = a.asset_kind AND b.logical_asset_id = a.logical_asset_id '
            'JOIN lodge_private.history_graph_inputs i ON i.source_kind = b.asset_kind '
            'AND i.access_source_id = b.asset_id '
            'WHERE a.asset_kind = $1 AND a.asset_id = changed.asset)) '
            'GROUP BY asset ORDER BY asset' USING source.asset_kind
        LOOP
            PERFORM lodge_private.refresh_history_graph_inputs(source.asset_kind, affected.asset, affected.requirements);
            IF EXISTS (SELECT 1 FROM lodge_private.history_access_sources
                WHERE asset_kind = source.asset_kind AND asset_id = affected.asset) THEN
                PERFORM pg_advisory_xact_lock(hashtextextended(
                    'asset_version:' || source.asset_kind || ':' || affected.asset, 0
                ));
                PERFORM lodge_private.refresh_history_access(
                    source.asset_kind, affected.asset, p_payload_extra => affected.requirements
                );
            END IF;
        END LOOP;
    END LOOP;
    RETURN NULL;
END
$fn$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
