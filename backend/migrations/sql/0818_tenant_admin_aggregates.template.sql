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
__INVENTORY__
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
