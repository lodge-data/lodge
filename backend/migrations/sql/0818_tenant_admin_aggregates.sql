-- Tenant administration reports that read every project of a tenant.
--
-- A person who holds a tenant capability such as tenant.asset.manage reports on
-- storage and asset health across the tenant's projects without being a member of
-- them, so the project-read policy returns them nothing. These functions return
-- only the aggregates and names the reports show, never record content. Each one
-- checks in SQL that the stamped person holds the capability, through the grant
-- rows the application's resolver reads, because project SQL and Python tools run
-- arbitrary statements as the runtime role and could call a definer function
-- directly. Record policies are applied by hand: access tuple, hold and pending
-- refresh, as in the indexed cohort probes.

CREATE OR REPLACE FUNCTION lodge_private.assert_tenant_capability(p_capability text)
RETURNS uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    actor uuid;
    tenant uuid;
BEGIN
    BEGIN
        actor := NULLIF(current_setting('lodge.principal_id', true), '')::uuid;
        tenant := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'tenant capability required' USING ERRCODE = '42501';
    END;
    IF actor IS NULL
       OR current_setting('lodge.principal_kind', true) IS DISTINCT FROM 'user'
       OR NOT lodge_private.tenant_capability_held(p_capability, actor, tenant) THEN
        RAISE EXCEPTION 'tenant capability required' USING ERRCODE = '42501';
    END IF;
    -- A tenant administrator reports on the tenant in scope, or on every tenant when the
    -- deployment administrator names none.
    RETURN tenant;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.assert_tenant_capability(text) FROM PUBLIC;

-- The visible assets of every project-scoped kind: id, name, size and kind only.
CREATE OR REPLACE FUNCTION lodge_private.tenant_asset_inventory(
    p_scoped boolean, p_tenant uuid, p_tuples uuid[]
) RETURNS TABLE(project_id uuid, kind text, id uuid, name text, size_metric integer,
                tenant_id uuid, updated_at timestamptz, archived boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    RETURN QUERY
    SELECT i.project_id, i.kind::text, i.id, i.name, i.size_metric, i.tenant_id, i.updated_at,
           i.archived
    FROM (
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT entities.id AS id, 'entity'::VARCHAR AS kind, CAST(entities.canonical_name AS TEXT) AS name, entities.project_id AS project_id, entities.tenant_id AS tenant_id, entities.created_at AS created_at, entities.updated_at AS updated_at, entities.archived_at AS archived_at, CAST(entities.mention_count AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(entities.entity_type AS TEXT) AS entity_type 
        FROM entities 
        WHERE (entities.project_branch_id IS NULL OR entities.project_branch_id = any(ARRAY(SELECT main_member.branch_id FROM project_main_members main_member WHERE main_member.state = 'member')) AND (ARRAY[entities.project_branch_id] <@ ARRAY(SELECT main_member.branch_id FROM project_main_members main_member WHERE main_member.state = 'member'))) AND ("entities".access_tuple_id IS NULL OR "entities".access_tuple_id = ANY (p_tuples)) AND "entities".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('entity'))) AND "entities".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "entities".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT data_tables.id AS id, 'datatable'::VARCHAR AS kind, CAST(data_tables.display_name AS TEXT) AS name, data_tables.project_id AS project_id, data_tables.tenant_id AS tenant_id, data_tables.created_at AS created_at, data_tables.updated_at AS updated_at, data_tables.archived_at AS archived_at, CAST(data_tables.row_count AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(data_tables.connector_config_id AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM data_tables 
        WHERE data_tables.project_branch_id IS NULL AND ("data_tables".access_tuple_id IS NULL OR "data_tables".access_tuple_id = ANY (p_tuples)) AND "data_tables".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('datatable'))) AND "data_tables".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "data_tables".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT model_assets.id AS id, 'model'::VARCHAR AS kind, CAST(model_assets.name AS TEXT) AS name, model_assets.project_id AS project_id, model_assets.tenant_id AS tenant_id, model_assets.created_at AS created_at, model_assets.updated_at AS updated_at, model_assets.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(model_assets.created_by AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM model_assets 
        WHERE model_assets.project_branch_id IS NULL AND ("model_assets".access_tuple_id IS NULL OR "model_assets".access_tuple_id = ANY (p_tuples)) AND "model_assets".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('model'))) AND "model_assets".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "model_assets".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT documents.id AS id, 'document'::VARCHAR AS kind, CAST(documents.title AS TEXT) AS name, documents.project_id AS project_id, documents.tenant_id AS tenant_id, documents.created_at AS created_at, documents.updated_at AS updated_at, documents.archived_at AS archived_at, CAST(documents.chunk_count AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(documents.connector_config_id AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM documents 
        WHERE documents.project_branch_id IS NULL AND ("documents".access_tuple_id IS NULL OR "documents".access_tuple_id = ANY (p_tuples)) AND "documents".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('document'))) AND "documents".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "documents".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT files.id AS id, 'file'::VARCHAR AS kind, CAST(files.name AS TEXT) AS name, files.project_id AS project_id, files.tenant_id AS tenant_id, files.created_at AS created_at, files.updated_at AS updated_at, files.archived_at AS archived_at, CAST(files.size_bytes AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM files 
        WHERE files.project_branch_id IS NULL AND (files.metadata IS NULL OR NOT ((files.metadata @> '{"test_run": true}'::jsonb::JSONB))) AND ("files".access_tuple_id IS NULL OR "files".access_tuple_id = ANY (p_tuples)) AND "files".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('file'))) AND "files".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "files".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT videos.id AS id, 'video'::VARCHAR AS kind, CAST(videos.name AS TEXT) AS name, videos.project_id AS project_id, videos.tenant_id AS tenant_id, videos.created_at AS created_at, videos.updated_at AS updated_at, videos.archived_at AS archived_at, CAST(videos.size_bytes AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(videos.source_file_id AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM videos 
        WHERE videos.project_branch_id IS NULL AND ("videos".access_tuple_id IS NULL OR "videos".access_tuple_id = ANY (p_tuples)) AND "videos".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('video'))) AND "videos".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "videos".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT document_workspaces.id AS id, 'document_workspace'::VARCHAR AS kind, CAST(document_workspaces.name AS TEXT) AS name, document_workspaces.project_id AS project_id, document_workspaces.tenant_id AS tenant_id, document_workspaces.created_at AS created_at, document_workspaces.updated_at AS updated_at, document_workspaces.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(document_workspaces.source_document_id AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM document_workspaces 
        WHERE document_workspaces.project_branch_id IS NULL AND ("document_workspaces".access_tuple_id IS NULL OR "document_workspaces".access_tuple_id = ANY (p_tuples)) AND "document_workspaces".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('document_workspace'))) AND "document_workspaces".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "document_workspaces".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT video_workspaces.id AS id, 'video_workspace'::VARCHAR AS kind, CAST(video_workspaces.name AS TEXT) AS name, video_workspaces.project_id AS project_id, video_workspaces.tenant_id AS tenant_id, video_workspaces.created_at AS created_at, video_workspaces.updated_at AS updated_at, video_workspaces.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(video_workspaces.video_id AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM video_workspaces 
        WHERE video_workspaces.project_branch_id IS NULL AND ("video_workspaces".access_tuple_id IS NULL OR "video_workspaces".access_tuple_id = ANY (p_tuples)) AND "video_workspaces".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('video_workspace'))) AND "video_workspaces".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "video_workspaces".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT network_mappings.id AS id, 'network_mapping'::VARCHAR AS kind, CAST(network_mappings.display_name AS TEXT) AS name, network_mappings.project_id AS project_id, network_mappings.tenant_id AS tenant_id, network_mappings.created_at AS created_at, network_mappings.updated_at AS updated_at, network_mappings.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM network_mappings 
        WHERE network_mappings.project_branch_id IS NULL AND ("network_mappings".access_tuple_id IS NULL OR "network_mappings".access_tuple_id = ANY (p_tuples)) AND "network_mappings".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('network_mapping'))) AND "network_mappings".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "network_mappings".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT network_workspaces.id AS id, 'network_workspace'::VARCHAR AS kind, CAST(network_workspaces.name AS TEXT) AS name, network_workspaces.project_id AS project_id, network_workspaces.tenant_id AS tenant_id, network_workspaces.created_at AS created_at, network_workspaces.updated_at AS updated_at, network_workspaces.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM network_workspaces 
        WHERE network_workspaces.project_branch_id IS NULL AND ("network_workspaces".access_tuple_id IS NULL OR "network_workspaces".access_tuple_id = ANY (p_tuples)) AND "network_workspaces".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('network_workspace'))) AND "network_workspaces".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "network_workspaces".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT spreadsheet_workspaces.id AS id, 'spreadsheet_workspace'::VARCHAR AS kind, CAST(spreadsheet_workspaces.name AS TEXT) AS name, spreadsheet_workspaces.project_id AS project_id, spreadsheet_workspaces.tenant_id AS tenant_id, spreadsheet_workspaces.created_at AS created_at, spreadsheet_workspaces.updated_at AS updated_at, spreadsheet_workspaces.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(NULL AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM spreadsheet_workspaces 
        WHERE spreadsheet_workspaces.project_branch_id IS NULL AND ("spreadsheet_workspaces".access_tuple_id IS NULL OR "spreadsheet_workspaces".access_tuple_id = ANY (p_tuples)) AND "spreadsheet_workspaces".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('spreadsheet_workspace'))) AND "spreadsheet_workspaces".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "spreadsheet_workspaces".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT app_workspaces.id AS id, 'app_workspace'::VARCHAR AS kind, CAST(app_workspaces.name AS TEXT) AS name, app_workspaces.project_id AS project_id, app_workspaces.tenant_id AS tenant_id, app_workspaces.created_at AS created_at, app_workspaces.updated_at AS updated_at, app_workspaces.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(app_workspaces.created_by AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM app_workspaces 
        WHERE app_workspaces.project_branch_id IS NULL AND ("app_workspaces".access_tuple_id IS NULL OR "app_workspaces".access_tuple_id = ANY (p_tuples)) AND "app_workspaces".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('app_workspace'))) AND "app_workspaces".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "app_workspaces".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT published_datasets.id AS id, 'published_dataset'::VARCHAR AS kind, CAST(published_datasets.label AS TEXT) AS name, published_datasets.project_id AS project_id, published_datasets.tenant_id AS tenant_id, published_datasets.created_at AS created_at, published_datasets.updated_at AS updated_at, published_datasets.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(published_datasets.published_by AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM published_datasets 
        WHERE published_datasets.project_branch_id IS NULL AND ("published_datasets".access_tuple_id IS NULL OR "published_datasets".access_tuple_id = ANY (p_tuples)) AND "published_datasets".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('published_dataset'))) AND "published_datasets".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "published_datasets".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT transforms.id AS id, 'transform'::VARCHAR AS kind, CAST(transforms.display_name AS TEXT) AS name, transforms.project_id AS project_id, transforms.tenant_id AS tenant_id, transforms.created_at AS created_at, transforms.updated_at AS updated_at, transforms.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(transforms.created_by AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM transforms 
        WHERE transforms.project_branch_id IS NULL AND ("transforms".access_tuple_id IS NULL OR "transforms".access_tuple_id = ANY (p_tuples)) AND "transforms".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('transform'))) AND "transforms".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "transforms".project_id IS NOT NULL) q
        UNION ALL
        SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, (q.archived_at IS NOT NULL) AS archived FROM (SELECT managed_pipeline_definitions.id AS id, 'workflow_automation'::VARCHAR AS kind, CAST(managed_pipeline_definitions.name AS TEXT) AS name, managed_pipeline_definitions.project_id AS project_id, managed_pipeline_definitions.tenant_id AS tenant_id, managed_pipeline_definitions.created_at AS created_at, managed_pipeline_definitions.updated_at AS updated_at, managed_pipeline_definitions.archived_at AS archived_at, CAST(NULL AS INTEGER) AS size_metric, CAST(managed_pipeline_definitions.owner_id AS UUID) AS owner_id, CAST(NULL AS UUID) AS source_ref, CAST(NULL AS TEXT) AS entity_type 
        FROM managed_pipeline_definitions 
        WHERE managed_pipeline_definitions.project_branch_id IS NULL AND ("managed_pipeline_definitions".access_tuple_id IS NULL OR "managed_pipeline_definitions".access_tuple_id = ANY (p_tuples)) AND "managed_pipeline_definitions".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('workflow_automation'))) AND "managed_pipeline_definitions".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())) AND "managed_pipeline_definitions".project_id IS NOT NULL) q
    ) i
    WHERE NOT p_scoped OR i.tenant_id = p_tenant;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.tenant_asset_inventory(boolean, uuid, uuid[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.caller_visible_tuples() RETURNS uuid[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT ARRAY(
        SELECT v.tuple_id FROM public.principal_visible_tuples v
        WHERE v.principal_kind = current_setting('lodge.principal_kind', true)
          AND v.principal_id = current_setting('lodge.principal_id', true))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.caller_visible_tuples() FROM PUBLIC;

-- Each asset's lineage status: the tenant's own reading first, then a deployment-wide one.
CREATE OR REPLACE FUNCTION lodge_private.tenant_asset_statuses(
    p_scoped boolean, p_tenant uuid, p_tuples uuid[]
) RETURNS TABLE(project_id uuid, kind text, id uuid, name text, size_metric integer,
                updated_at timestamptz, status text, computed_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT i.project_id, i.kind, i.id, i.name, i.size_metric, i.updated_at,
           CASE WHEN h.status IN ('isolated', 'source', 'terminal', 'intermediate')
                THEN h.status ELSE 'unknown' END,
           h.computed_at
    FROM lodge_private.tenant_asset_inventory(p_scoped, p_tenant, p_tuples) i
    LEFT JOIN LATERAL (
        SELECT a.value->>'status' AS status, a.computed_at
        FROM public.asset_health a
        WHERE a.metric_name = 'lineage_status' AND a.asset_kind = i.kind AND a.asset_id = i.id
          AND jsonb_typeof(a.value) = 'object' AND jsonb_typeof(a.value->'status') = 'string'
          AND (a.tenant_id IS NOT DISTINCT FROM i.tenant_id OR a.tenant_id IS NULL)
        ORDER BY (a.tenant_id IS NULL)
        LIMIT 1
    ) h ON true
    WHERE NOT i.archived
$fn$;
REVOKE ALL ON FUNCTION lodge_private.tenant_asset_statuses(boolean, uuid, uuid[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.lodge_admin_asset_health_summary()
RETURNS TABLE(project_id uuid, project_name text, kind text, total bigint, empty bigint,
              isolated bigint, source bigint, terminal bigint, intermediate bigint,
              unknown bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := lodge_private.assert_tenant_capability('tenant.asset.manage');
BEGIN
    RETURN QUERY
    SELECT s.project_id, p.name::text, s.kind, count(*),
           count(*) FILTER (WHERE s.size_metric = 0),
           count(*) FILTER (WHERE s.status = 'isolated'),
           count(*) FILTER (WHERE s.status = 'source'),
           count(*) FILTER (WHERE s.status = 'terminal'),
           count(*) FILTER (WHERE s.status = 'intermediate'),
           count(*) FILTER (WHERE s.status = 'unknown')
    FROM lodge_private.tenant_asset_statuses(
        tenant IS NOT NULL, tenant, lodge_private.caller_visible_tuples()) s
    LEFT JOIN public.projects p ON p.id = s.project_id
    GROUP BY s.project_id, p.name, s.kind
    ORDER BY lower(coalesce(p.name, '')), s.kind;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_admin_asset_health_exceptions(p_limit integer)
RETURNS TABLE(project_id uuid, project_name text, kind text, asset_id uuid, asset_name text,
              status text, computed_at timestamptz, updated_at timestamptz)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := lodge_private.assert_tenant_capability('tenant.asset.manage');
BEGIN
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 5000 THEN
        RAISE EXCEPTION 'invalid limit' USING ERRCODE = '22023';
    END IF;
    RETURN QUERY
    SELECT s.project_id, p.name::text, s.kind, s.id, s.name,
           CASE WHEN s.size_metric = 0 THEN 'empty' ELSE s.status END,
           s.computed_at, s.updated_at
    FROM lodge_private.tenant_asset_statuses(
        tenant IS NOT NULL, tenant, lodge_private.caller_visible_tuples()) s
    LEFT JOIN public.projects p ON p.id = s.project_id
    WHERE s.size_metric = 0 OR s.status IN ('isolated', 'unknown')
    ORDER BY CASE WHEN s.size_metric = 0 THEN 1 WHEN s.status = 'unknown' THEN 0 ELSE 2 END,
             lower(coalesce(p.name, '')), s.kind, lower(coalesce(s.name, ''))
    LIMIT p_limit;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_admin_storage_footprint()
RETURNS TABLE(project_id uuid, project_name text, document_count bigint, document_chunks bigint,
              datatable_count bigint, datatable_rows bigint, datatable_bytes bigint,
              document_workspace_bytes bigint, document_attachment_bytes bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := lodge_private.assert_tenant_capability('tenant.asset.manage');
    tuples uuid[] := lodge_private.caller_visible_tuples();
BEGIN
    RETURN QUERY
    WITH allowed AS (
        SELECT p.id, p.name FROM public.projects p WHERE tenant IS NULL OR p.tenant_id = tenant
    ), docs AS (
        SELECT d.project_id, count(*) AS n, coalesce(sum(d.chunk_count), 0) AS chunks
        FROM public.documents d JOIN allowed a ON a.id = d.project_id
        WHERE (d.access_tuple_id IS NULL OR d.access_tuple_id = ANY (tuples))
          AND d.id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('document')))
          AND d.project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects()))
        GROUP BY d.project_id
    ), tables AS (
        SELECT t.project_id, count(*) AS n, coalesce(sum(t.row_count), 0) AS row_total,
               coalesce(sum(s.total_size_bytes), 0) AS bytes
        FROM public.data_tables t JOIN allowed a ON a.id = t.project_id
        LEFT JOIN public.data_table_stats s ON s.datatable_id = t.id
        WHERE (t.access_tuple_id IS NULL OR t.access_tuple_id = ANY (tuples))
          AND t.id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('datatable')))
          AND t.project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects()))
        GROUP BY t.project_id
    ), workspaces AS (
        SELECT w.project_id, coalesce(sum(w.size_bytes), 0) AS bytes
        FROM public.document_workspaces w JOIN allowed a ON a.id = w.project_id
        WHERE w.size_bytes IS NOT NULL
          AND (w.access_tuple_id IS NULL OR w.access_tuple_id = ANY (tuples))
          AND w.id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('document_workspace')))
          AND w.project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects()))
        GROUP BY w.project_id
    ), attachments AS (
        SELECT t.project_id, coalesce(sum(t.size_bytes), 0) AS bytes
        FROM public.document_workspace_attachments t JOIN allowed a ON a.id = t.project_id
        WHERE EXISTS (
            SELECT 1 FROM public.document_workspaces w
            WHERE w.id = t.workspace_id AND w.project_id = t.project_id
              AND (w.access_tuple_id IS NULL OR w.access_tuple_id = ANY (tuples))
              AND w.id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('document_workspace')))
              AND w.project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects())))
        GROUP BY t.project_id
    ), ids AS (
        SELECT docs.project_id FROM docs UNION SELECT tables.project_id FROM tables
        UNION SELECT workspaces.project_id FROM workspaces
        UNION SELECT attachments.project_id FROM attachments
    )
    SELECT ids.project_id, a.name::text, coalesce(docs.n, 0)::bigint,
           coalesce(docs.chunks, 0)::bigint, coalesce(tables.n, 0)::bigint,
           coalesce(tables.row_total, 0)::bigint, coalesce(tables.bytes, 0)::bigint,
           coalesce(workspaces.bytes, 0)::bigint, coalesce(attachments.bytes, 0)::bigint
    FROM ids JOIN allowed a ON a.id = ids.project_id
    LEFT JOIN docs ON docs.project_id = ids.project_id
    LEFT JOIN tables ON tables.project_id = ids.project_id
    LEFT JOIN workspaces ON workspaces.project_id = ids.project_id
    LEFT JOIN attachments ON attachments.project_id = ids.project_id;
END
$fn$;

-- Active and archived asset counts per project, for the project list.
CREATE OR REPLACE FUNCTION public.lodge_admin_project_asset_counts()
RETURNS TABLE(project_id uuid, active_count bigint, archived_count bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := lodge_private.assert_tenant_capability('tenant.settings.read');
BEGIN
    RETURN QUERY
    SELECT i.project_id, count(*) FILTER (WHERE NOT i.archived),
           count(*) FILTER (WHERE i.archived)
    FROM lodge_private.tenant_asset_inventory(
        tenant IS NOT NULL, tenant, lodge_private.caller_visible_tuples()) i
    GROUP BY i.project_id;
END
$fn$;

DO $grant$
DECLARE
    fn text;
BEGIN
    FOREACH fn IN ARRAY ARRAY[
        'public.lodge_admin_asset_health_summary()',
        'public.lodge_admin_asset_health_exceptions(integer)',
        'public.lodge_admin_storage_footprint()',
        'public.lodge_admin_project_asset_counts()'
    ] LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', fn);
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO lodge_app', fn);
        END IF;
    END LOOP;
END
$grant$;
