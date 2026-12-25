-- Journal a hosted-app read input only where a cached read can observe the change.
--
-- 0909 dropped every update that changed only an input's bookkeeping columns.
-- Two of those columns are observable: a full entity page attaches each record's
-- profile with its freshness (status, source fingerprint, materialized_at,
-- last_source_at), and decides from materialized_at whether the profile's values
-- are behind the record. Those columns now journal a facet of their own,
-- 'public.entity_profiles#freshness', which the entity page reads and the
-- operational runtime and relationship reads (which never attach a profile) do not.
--
-- A tabular projection run also rewrites the project's relationship-join
-- contributions (rows with no entity, or with a relationship) by deleting and
-- reinserting them, and restamps every contribution's materialization. A cached
-- read consults a contribution only in bundle_source_row_exists_sql: a row with
-- an entity and no relationship, matched on project, tenant, branch, mapping,
-- entity and row key. Rows outside that shape, and the materialization stamp
-- columns, are therefore not journaled.
--
-- Every other table, column, insert, delete and truncate journals as before, and
-- the policy clock is unchanged.

-- How the cached reads observe an input, or no row for an input every change
-- of which is observable:
--   ignored        columns no cached read observes;
--   facet          the facet journaled when only facet_columns (and ignored
--                  columns) changed: '<input>#<facet>';
--   facet_columns  columns only the reads that name the facet observe;
--   unread_rows    format() predicate over %1$s: rows no cached read observes.
CREATE OR REPLACE FUNCTION lodge_private.read_input_observation(
    p_input text,
    OUT ignored text[], OUT facet text, OUT facet_columns text[], OUT unread_rows text
) LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $fn$
    SELECT rules.ignored, rules.facet, rules.facet_columns, rules.unread_rows
    FROM (VALUES
        ('public.entity_profiles',
         ARRAY['updated_at','projection_run_id'],
         'freshness',
         ARRAY['materialized_at','last_source_at','freshness_status','source_fingerprint'],
         NULL::text),
        ('public.entity_tabular_contributions',
         ARRAY['updated_at','projection_run_id','materialization_run_id',
               'source_materialization_id','source_transaction_id'],
         NULL::text, NULL::text[],
         '(%1$s.entity_id IS NULL OR %1$s.relationship_id IS NOT NULL)'),
        ('public.ontology_projection_runs',
         ARRAY['updated_at','status','stage_statuses','started_at','completed_at',
               'failure_summary','metadata_json','entity_count','relationship_count',
               'entity_contribution_count','relationship_contribution_count',
               'property_provenance_count','entity_profile_count','records_extracted',
               'records_parsed','entities_bound','entities_unbound','relations_parsed',
               'edges_created','proposal_counts'],
         NULL::text, NULL::text[], NULL::text)
    ) AS rules(input, ignored, facet, facet_columns, unread_rows)
    WHERE rules.input = p_input
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_input_observation(text) FROM PUBLIC;

-- The (project_id, input) journal rows of one statement on an input that has an
-- observation rule. $1 is the input, $2 its ignored columns, $3 its facet
-- columns, $4 its facet. p_new and p_old are the statement's transition tables.
CREATE OR REPLACE FUNCTION lodge_private.read_input_observed_sql(
    p_op text, p_new text, p_old text, p_unread_rows text
) RETURNS text LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $fn$
DECLARE
    read_new text := CASE WHEN p_unread_rows IS NULL THEN 'true'
                          ELSE 'NOT '||format(p_unread_rows, 'n') END;
    read_old text := CASE WHEN p_unread_rows IS NULL THEN 'true'
                          ELSE 'NOT '||format(p_unread_rows, 'o') END;
BEGIN
    IF p_op = 'INSERT' THEN
        RETURN 'SELECT n.project_id, $1 FROM '||p_new||' n WHERE '||read_new;
    ELSIF p_op = 'DELETE' THEN
        RETURN 'SELECT o.project_id, $1 FROM '||p_old||' o WHERE '||read_old;
    END IF;
    RETURN 'SELECT v.project_id, CASE '
        ||'WHEN (to_jsonb(n) - $2 - $3) IS DISTINCT FROM (to_jsonb(o) - $2 - $3) THEN $1 '
        ||'WHEN $4 IS NOT NULL AND (to_jsonb(n) - $2) IS DISTINCT FROM (to_jsonb(o) - $2) '
        ||'THEN $1 || ''#'' || $4 END '
        ||'FROM '||p_new||' n JOIN '||p_old||' o USING (id) '
        ||'CROSS JOIN LATERAL (VALUES (n.project_id), (o.project_id)) v(project_id) '
        ||'WHERE ('||read_new||' OR '||read_old||')';
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_input_observed_sql(text, text, text, text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.read_input_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    rows_sql text;
    journal_sql text;
    rule record;
BEGIN
    SELECT * INTO rule FROM lodge_private.read_input_observation(TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME);
    IF TG_OP='TRUNCATE' THEN
        journal_sql:='SELECT id, $1 FROM public.projects';
    ELSIF rule.ignored IS NOT NULL THEN
        IF TG_ARGV[0] <> 'project' THEN
            RAISE EXCEPTION 'Read-input observation rules need project mode on %', TG_TABLE_NAME;
        END IF;
        journal_sql:=lodge_private.read_input_observed_sql(
            TG_OP, 'read_input_new', 'read_input_old', rule.unread_rows);
    ELSE
        rows_sql:=CASE TG_OP WHEN 'INSERT' THEN 'SELECT * FROM read_input_new'
            WHEN 'DELETE' THEN 'SELECT * FROM read_input_old'
            ELSE 'SELECT * FROM read_input_new UNION ALL SELECT * FROM read_input_old' END;
        journal_sql:=CASE TG_ARGV[0]
            WHEN 'project' THEN
                'SELECT project_id, $1 FROM ('||rows_sql||') changed'
            WHEN 'project_or_tenant' THEN
                'SELECT project_id, $1 FROM ('||rows_sql||') changed WHERE project_id IS NOT NULL '
                ||'UNION SELECT p.id, $1 FROM public.projects p JOIN ('||rows_sql||') changed '
                ||'ON changed.project_id IS NULL AND (changed.tenant_id IS NULL '
                ||'OR p.tenant_id=changed.tenant_id)'
            WHEN 'publication' THEN
                'SELECT p.project_id, $1 FROM ('||rows_sql||') changed '
                ||'JOIN public.public_app_publications p ON p.id=changed.publication_id'
        END;
        IF journal_sql IS NULL THEN
            RAISE EXCEPTION 'Unknown read input mode %', TG_ARGV[0];
        END IF;
    END IF;
    EXECUTE 'INSERT INTO lodge_private.read_input_changes(project_id,input) '
        ||'SELECT DISTINCT touched.project_id, touched.input '
        ||'FROM ('||journal_sql||') touched(project_id, input) '
        ||'WHERE touched.project_id IS NOT NULL AND touched.input IS NOT NULL '
        ||'ON CONFLICT (project_id,input,xact_id) DO NOTHING'
        USING TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME, coalesce(rule.ignored, '{}'),
              coalesce(rule.facet_columns, '{}'), rule.facet;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.read_input_changed() FROM PUBLIC;

-- The policy clock advances exactly as before (0754, 0907, 0909); only its
-- journal write follows the input's observation rule.
CREATE OR REPLACE FUNCTION lodge_private.network_analysis_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    rows_sql text;
    projects_sql text;
    changes text;
    journal_sql text := 'SELECT project_id, $1 FROM clocked';
    rule record;
BEGIN
    SELECT * INTO rule FROM lodge_private.read_input_observation(TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME);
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
        IF rule.ignored IS NOT NULL THEN
            IF TG_ARGV[0] <> 'project' THEN
                RAISE EXCEPTION 'Read-input observation rules need project mode on %', TG_TABLE_NAME;
            END IF;
            journal_sql:=lodge_private.read_input_observed_sql(
                TG_OP, 'analysis_new', 'analysis_old', rule.unread_rows);
        END IF;
    END IF;
    -- One clock append per affected project and statement (a data-modifying CTE
    -- runs whether or not the journal reads it). MVCC restores the exact prior
    -- clock on rollback; no row's version chain grows on conflict.
    EXECUTE 'WITH clocked AS (INSERT INTO lodge_private.network_analysis_changes(project_id) '
        ||projects_sql||' RETURNING project_id) '
        ||'INSERT INTO lodge_private.read_input_changes(project_id,input) '
        ||'SELECT DISTINCT journal.project_id, journal.input '
        ||'FROM ('||journal_sql||') journal(project_id, input) '
        ||'WHERE journal.project_id IS NOT NULL AND journal.input IS NOT NULL '
        ||'ON CONFLICT (project_id,input,xact_id) DO NOTHING'
        USING TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME, coalesce(rule.ignored, '{}'),
              coalesce(rule.facet_columns, '{}'), rule.facet;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_analysis_changed() FROM PUBLIC;

DROP FUNCTION IF EXISTS lodge_private.read_input_changed_rows_sql(text, text);
DROP FUNCTION IF EXISTS lodge_private.read_input_ignored_columns(text);
