CREATE OR REPLACE FUNCTION lodge_asset_endpoint_visible(p_kind text, p_id uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    -- Static statements cache their plans; each read still applies the
    -- endpoint's current invoker RLS, including changed grants or restrictions.
    CASE p_kind
        WHEN 'entity' THEN
            RETURN EXISTS (SELECT 1 FROM public.entities WHERE id = p_id);
        WHEN 'relationship' THEN
            RETURN EXISTS (SELECT 1 FROM public.entity_relationships WHERE id = p_id);
        WHEN 'connector' THEN
            RETURN EXISTS (SELECT 1 FROM public.connector_configs WHERE id = p_id);
        WHEN 'datatable' THEN
            RETURN EXISTS (SELECT 1 FROM public.data_tables WHERE id = p_id);
        WHEN 'model' THEN
            RETURN EXISTS (SELECT 1 FROM public.model_assets WHERE id = p_id);
        WHEN 'document' THEN
            RETURN EXISTS (SELECT 1 FROM public.documents WHERE id = p_id);
        WHEN 'web_corpus' THEN
            RETURN EXISTS (SELECT 1 FROM public.web_corpora WHERE id = p_id);
        WHEN 'file' THEN
            RETURN EXISTS (SELECT 1 FROM public.files WHERE id = p_id);
        WHEN 'video' THEN
            RETURN EXISTS (SELECT 1 FROM public.videos WHERE id = p_id);
        WHEN 'tabular_ontology_mapping' THEN
            RETURN EXISTS (SELECT 1 FROM public.tabular_ontology_mappings WHERE id = p_id);
        WHEN 'network_graph_projection' THEN
            RETURN EXISTS (SELECT 1 FROM public.network_graph_projections WHERE id = p_id);
        WHEN 'network_mapping' THEN
            RETURN EXISTS (SELECT 1 FROM public.network_mappings WHERE id = p_id);
        WHEN 'conversation' THEN
            RETURN EXISTS (SELECT 1 FROM public.conversations WHERE id = p_id);
        WHEN 'ontology_operation' THEN
            RETURN EXISTS (SELECT 1 FROM public.ontology_operation_runs WHERE id = p_id);
        WHEN 'document_workspace' THEN
            RETURN EXISTS (SELECT 1 FROM public.document_workspaces WHERE id = p_id);
        WHEN 'video_workspace' THEN
            RETURN EXISTS (SELECT 1 FROM public.video_workspaces WHERE id = p_id);
        WHEN 'network_workspace' THEN
            RETURN EXISTS (SELECT 1 FROM public.network_workspaces WHERE id = p_id);
        WHEN 'spreadsheet_workspace' THEN
            RETURN EXISTS (SELECT 1 FROM public.spreadsheet_workspaces WHERE id = p_id);
        WHEN 'ontology_workspace' THEN
            RETURN EXISTS (SELECT 1 FROM public.ontology_workspaces WHERE id = p_id)
                OR ((SELECT lodge_has_access_principal()) AND EXISTS (SELECT 1 FROM public.projects WHERE id = p_id));
        WHEN 'app_workspace' THEN
            RETURN EXISTS (SELECT 1 FROM public.app_workspaces WHERE id = p_id);
        WHEN 'published_dataset' THEN
            RETURN EXISTS (SELECT 1 FROM public.published_datasets WHERE id = p_id);
        WHEN 'transform' THEN
            RETURN EXISTS (SELECT 1 FROM public.transforms WHERE id = p_id);
        WHEN 'workflow_automation' THEN
            RETURN EXISTS (SELECT 1 FROM public.managed_pipeline_definitions WHERE id = p_id);
        WHEN 'ontology_studio' THEN
            RETURN (SELECT lodge_has_access_principal()) AND EXISTS (SELECT 1 FROM public.projects WHERE id = p_id);
        WHEN 'model_studio' THEN
            RETURN EXISTS (SELECT 1 FROM public.projects WHERE id = p_id);
        ELSE RETURN false;
    END CASE;
END
$fn$;

