-- A rewrite that changes only an input's bookkeeping columns is not a change
-- any hosted-app read can observe, so it no longer moves the read journal.
--
-- A tabular projection run re-projects every entity type of a materialization
-- and rewrites each profile and contribution with the same content, a new
-- projection_run_id and new timestamps. None of the cached reads returns, sorts
-- or filters on those columns, and no row-level security policy reads them; the
-- one projection-run column a read uses is source_materialization_id (bundled
-- relationship rows), which a run never changes. Inserts, deletes, truncates and
-- every other column still journal, and the policy clock is unchanged.

-- The columns of an input whose change alone is invisible to every hosted-app
-- read. NULL for every other input: any update of it is journaled.
CREATE OR REPLACE FUNCTION lodge_private.read_input_ignored_columns(p_input text)
RETURNS text[] LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $fn$
    SELECT CASE p_input
        WHEN 'public.entity_profiles' THEN
            ARRAY['updated_at','materialized_at','projection_run_id','last_source_at']
        WHEN 'public.entity_tabular_contributions' THEN
            ARRAY['updated_at','projection_run_id']
        WHEN 'public.ontology_projection_runs' THEN
            ARRAY['updated_at','status','stage_statuses','started_at','completed_at',
                  'failure_summary','metadata_json','entity_count','relationship_count',
                  'entity_contribution_count','relationship_contribution_count',
                  'property_provenance_count','entity_profile_count','records_extracted',
                  'records_parsed','entities_bound','entities_unbound','relations_parsed',
                  'edges_created','proposal_counts']
    END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_input_ignored_columns(text) FROM PUBLIC;

-- The projects of an update's rows that changed outside the input's ignored
-- columns, old and new project alike; $2 is the ignored-column array.
CREATE OR REPLACE FUNCTION lodge_private.read_input_changed_rows_sql(p_new text, p_old text)
RETURNS text LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $fn$
    SELECT 'SELECT v.project_id FROM '||p_new||' n JOIN '||p_old||' o USING (id) '
        ||'CROSS JOIN LATERAL (VALUES (n.project_id), (o.project_id)) v(project_id) '
        ||'WHERE (to_jsonb(n) - $2) IS DISTINCT FROM (to_jsonb(o) - $2)'
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_input_changed_rows_sql(text, text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.read_input_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    rows_sql text;
    projects_sql text;
    ignored text[] := lodge_private.read_input_ignored_columns(TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME);
BEGIN
    IF TG_OP='TRUNCATE' THEN
        projects_sql:='SELECT id FROM public.projects';
    ELSIF TG_OP='UPDATE' AND ignored IS NOT NULL THEN
        IF TG_ARGV[0] <> 'project' THEN
            RAISE EXCEPTION 'Ignored read-input columns need project mode on %', TG_TABLE_NAME;
        END IF;
        projects_sql:=lodge_private.read_input_changed_rows_sql('read_input_new', 'read_input_old');
    ELSE
        rows_sql:=CASE TG_OP WHEN 'INSERT' THEN 'SELECT * FROM read_input_new'
            WHEN 'DELETE' THEN 'SELECT * FROM read_input_old'
            ELSE 'SELECT * FROM read_input_new UNION ALL SELECT * FROM read_input_old' END;
        projects_sql:=CASE TG_ARGV[0]
            WHEN 'project' THEN
                'SELECT project_id FROM ('||rows_sql||') changed WHERE project_id IS NOT NULL'
            WHEN 'project_or_tenant' THEN
                'SELECT project_id FROM ('||rows_sql||') changed WHERE project_id IS NOT NULL '
                ||'UNION SELECT p.id FROM public.projects p JOIN ('||rows_sql||') changed '
                ||'ON changed.project_id IS NULL AND (changed.tenant_id IS NULL '
                ||'OR p.tenant_id=changed.tenant_id)'
            WHEN 'publication' THEN
                'SELECT p.project_id FROM ('||rows_sql||') changed '
                ||'JOIN public.public_app_publications p ON p.id=changed.publication_id'
        END;
        IF projects_sql IS NULL THEN
            RAISE EXCEPTION 'Unknown read input mode %', TG_ARGV[0];
        END IF;
    END IF;
    EXECUTE 'INSERT INTO lodge_private.read_input_changes(project_id,input) '
        ||'SELECT DISTINCT touched.project_id,$1 FROM ('||projects_sql||') touched(project_id) '
        ||'WHERE touched.project_id IS NOT NULL '
        ||'ON CONFLICT (project_id,input,xact_id) DO NOTHING'
        USING TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME, ignored;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_input_changed() FROM PUBLIC;

-- The policy clock advances exactly as before (0754, 0907); only its journal
-- write skips an update that changed nothing outside the ignored columns.
CREATE OR REPLACE FUNCTION lodge_private.network_analysis_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    rows_sql text;
    projects_sql text;
    changes text;
    journal_sql text := 'SELECT project_id FROM clocked';
    ignored text[] := lodge_private.read_input_ignored_columns(TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME);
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
        IF TG_OP='UPDATE' AND ignored IS NOT NULL THEN
            IF TG_ARGV[0] <> 'project' THEN
                RAISE EXCEPTION 'Ignored read-input columns need project mode on %', TG_TABLE_NAME;
            END IF;
            journal_sql:=lodge_private.read_input_changed_rows_sql('analysis_new', 'analysis_old');
        END IF;
    END IF;
    -- One clock append per affected project and statement (a data-modifying CTE
    -- runs whether or not the journal reads it). MVCC restores the exact prior
    -- clock on rollback; no row's version chain grows on conflict.
    EXECUTE 'WITH clocked AS (INSERT INTO lodge_private.network_analysis_changes(project_id) '
        ||projects_sql||' RETURNING project_id) '
        ||'INSERT INTO lodge_private.read_input_changes(project_id,input) '
        ||'SELECT DISTINCT journal.project_id,$1 FROM ('||journal_sql||') journal(project_id) '
        ||'WHERE journal.project_id IS NOT NULL '
        ||'ON CONFLICT (project_id,input,xact_id) DO NOTHING'
        USING TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME, ignored;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_analysis_changed() FROM PUBLIC;
