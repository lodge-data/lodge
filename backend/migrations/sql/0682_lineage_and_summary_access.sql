CREATE FUNCTION lodge_asset_endpoint_visible(p_kind text, p_id uuid) RETURNS boolean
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

CREATE FUNCTION lodge_project_unrestricted_access(p_project uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    caller_role text := CASE current_setting('role')
        WHEN 'none' THEN session_user ELSE current_setting('role') END;
    privileged boolean;
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE') INTO privileged
    FROM pg_roles r JOIN pg_class c ON c.oid = 'public.access_tuples'::regclass
    WHERE r.rolname = caller_role;
    IF privileged THEN
        RETURN true;
    END IF;
    IF NOT public.lodge_has_access_principal() THEN
        RETURN false;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.projects WHERE id = p_project
          AND (tenant_id IS NULL OR tenant_id IS NOT DISTINCT FROM tenant)
    ) THEN
        RETURN false;
    END IF;
    RETURN NOT EXISTS (
        SELECT 1 FROM public.access_tuples t WHERE t.project_id = p_project
          AND NOT EXISTS (
              SELECT 1 FROM public.principal_visible_tuples v
              WHERE v.tuple_id = t.id AND (v.tenant_id IS NOT DISTINCT FROM tenant
                  OR (v.tenant_id IS NULL AND v.project_id IN (
                      SELECT id FROM public.projects WHERE tenant_id IS NULL
                  )))
                AND v.principal_kind = NULLIF(current_setting('lodge.principal_kind', true), '')
                AND v.principal_id = NULLIF(current_setting('lodge.principal_id', true), '')
          )
    );
END
$fn$;
REVOKE ALL ON FUNCTION lodge_project_unrestricted_access(uuid) FROM PUBLIC;
