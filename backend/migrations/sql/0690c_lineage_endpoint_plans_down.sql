CREATE OR REPLACE FUNCTION lodge_asset_endpoint_visible(p_kind text, p_id uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    relation text;
    visible boolean;
BEGIN
    relation := CASE p_kind
        WHEN 'entity' THEN 'entities'
        WHEN 'relationship' THEN 'entity_relationships'
        WHEN 'connector' THEN 'connector_configs'
        WHEN 'datatable' THEN 'data_tables'
        WHEN 'model' THEN 'model_assets'
        WHEN 'document' THEN 'documents'
        WHEN 'web_corpus' THEN 'web_corpora'
        WHEN 'file' THEN 'files'
        WHEN 'video' THEN 'videos'
        WHEN 'tabular_ontology_mapping' THEN 'tabular_ontology_mappings'
        WHEN 'network_graph_projection' THEN 'network_graph_projections'
        WHEN 'network_mapping' THEN 'network_mappings'
        WHEN 'conversation' THEN 'conversations'
        WHEN 'ontology_operation' THEN 'ontology_operation_runs'
        WHEN 'document_workspace' THEN 'document_workspaces'
        WHEN 'video_workspace' THEN 'video_workspaces'
        WHEN 'network_workspace' THEN 'network_workspaces'
        WHEN 'spreadsheet_workspace' THEN 'spreadsheet_workspaces'
        WHEN 'ontology_workspace' THEN 'ontology_workspaces'
        WHEN 'app_workspace' THEN 'app_workspaces'
        WHEN 'published_dataset' THEN 'published_datasets'
        WHEN 'transform' THEN 'transforms'
        WHEN 'workflow_automation' THEN 'managed_pipeline_definitions'
        WHEN 'model_studio' THEN 'projects'
    END;
    IF relation IS NULL THEN
        RETURN false;
    END IF;
    -- Deliberately invoker security: the endpoint's own policy makes the
    -- decision, including a restriction changed after this edge was created.
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.%I WHERE id = $1)', relation)
        INTO visible USING p_id;
    RETURN visible;
END
$fn$;
