-- Each transaction owns one private journal row per project. Advancing its id
-- on every statement observes changes within that transaction, without making
-- separate writers contend on one project row. The count covers late commits.
CREATE OR REPLACE FUNCTION lodge_private.network_analysis_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rows_sql text; projects_sql text; changes text;
BEGIN
    IF TG_OP='TRUNCATE' THEN
        projects_sql:='SELECT id FROM public.projects';
    ELSE
        rows_sql:=CASE TG_OP WHEN 'INSERT' THEN 'SELECT * FROM analysis_new'
            WHEN 'DELETE' THEN 'SELECT * FROM analysis_old'
            ELSE 'SELECT * FROM analysis_new UNION ALL SELECT * FROM analysis_old' END;
        IF TG_OP='UPDATE' AND TG_TABLE_NAME IN ('users','projects','tenants','asset_embed_tokens') THEN
            changes:=CASE TG_TABLE_NAME
                WHEN 'users' THEN '(n.is_active,n.is_admin,n.tenant_id,n.email,n.us_person_certified) IS DISTINCT FROM (o.is_active,o.is_admin,o.tenant_id,o.email,o.us_person_certified)'
                WHEN 'projects' THEN '(n.owner_id,n.tenant_id,n.active_entity_graph_revision_id,n.irb_metadata,n.export_controls,n.ferpa_protected) IS DISTINCT FROM (o.owner_id,o.tenant_id,o.active_entity_graph_revision_id,o.irb_metadata,o.export_controls,o.ferpa_protected)'
                WHEN 'asset_embed_tokens' THEN '(n.asset_kind,n.asset_id,n.tenant_id,n.content_mode,n.revoked_at,n.expires_at,n.max_views) IS DISTINCT FROM (o.asset_kind,o.asset_id,o.tenant_id,o.content_mode,o.revoked_at,o.expires_at,o.max_views)'
                ELSE '(n.status,n.deleted_at) IS DISTINCT FROM (o.status,o.deleted_at)' END;
            rows_sql:='SELECT n.* FROM analysis_new n JOIN analysis_old o USING(id) WHERE '||changes
                ||' UNION ALL SELECT o.* FROM analysis_new n JOIN analysis_old o USING(id) WHERE '||changes;
        END IF;
        projects_sql:=CASE TG_ARGV[0]
            WHEN 'project' THEN 'SELECT DISTINCT project_id FROM ('||rows_sql||') changed WHERE project_id IS NOT NULL'
            WHEN 'self' THEN 'SELECT DISTINCT id FROM ('||rows_sql||') changed'
            WHEN 'projection' THEN 'SELECT DISTINCT p.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.network_graph_projections p ON p.id=changed.projection_id'
            WHEN 'revision' THEN 'SELECT DISTINCT r.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.entity_graph_revisions r ON r.id=changed.revision_id'
            WHEN 'contribution' THEN 'SELECT DISTINCT c.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.entity_tabular_contributions c ON c.id=changed.entity_tabular_contribution_id'
            ELSE 'SELECT DISTINCT p.id FROM public.projects p JOIN ('||rows_sql||') changed '
                ||'ON (to_jsonb(changed)->>''tenant_id'') IS NULL '
                ||'OR p.tenant_id=(to_jsonb(changed)->>''tenant_id'')::uuid'
        END;
    END IF;
    -- One row per project per transaction records the change; readers key on
    -- (max(id), count), so a committed change always moves the identity. Doing
    -- nothing on repeat statements keeps a long transaction (a data conversion,
    -- a large rule application) from re-versioning one row per statement, which
    -- made every later conflict check walk the whole version chain.
    EXECUTE 'INSERT INTO lodge_private.network_analysis_changes(project_id) '||projects_sql
        ||' ON CONFLICT(project_id,xact_id) DO NOTHING';
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_analysis_changed() FROM PUBLIC;
